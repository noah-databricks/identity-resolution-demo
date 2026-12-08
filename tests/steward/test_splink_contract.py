"""Contract: a Splink-style release imports, validates and renders its evidence."""
from dataclasses import asdict
from pathlib import Path
import json
import math

import pytest
from fastapi.testclient import TestClient

import splink_fixture as fx
from api import authenticated_actor, create_app
from domain import InvalidDecision, public_pair
from import_release import (DECISION_COLUMNS, MAPPING_COLUMNS, SOURCE_COLUMNS, SPECS,
                            ReleaseManifest, SnapshotReader, preflight, truth_like_columns)
from reviewer import pipeline_observations
from source_adapter import pair_evidence
from store import load_case

FIXTURE = Path(__file__).with_name('fixtures') / 'splink_case.json'


def test_splink_manifest_in_sibling_resolution_schema_parses():
    manifest = ReleaseManifest.parse(fx.manifest())
    assert manifest.schema == 'resolution_splink_v4'
    assert manifest.metadata['generator_version'] == 'v4.1'


@pytest.mark.parametrize('table', ['larkhaven_identity_demo.truth.operational_source_snapshot',
    'larkhaven_identity_demo.evaluation_v4.operational_source_snapshot',
    'larkhaven_identity_demo.resolution_splink_v4.operational_source_snapshot x',
    'other_catalog.resolution_splink_v4.operational_source_snapshot'])
def test_non_resolution_schemas_refused(table):
    value = fx.manifest()
    value['snapshots']['sources']['table'] = table
    with pytest.raises(InvalidDecision):
        ReleaseManifest.parse(value)


def test_snapshots_from_two_resolver_schemas_refused():
    value = fx.manifest()
    value['snapshots']['sources']['table'] = 'larkhaven_identity_demo.resolution.operational_source_snapshot'
    with pytest.raises(InvalidDecision, match='one resolver schema'):
        ReleaseManifest.parse(value)


def test_unexpected_manifest_field_is_named():
    with pytest.raises(InvalidDecision, match='created_by'):
        ReleaseManifest.parse({**fx.manifest(), 'created_by': 'someone'})


def test_splink_release_builds_cases_with_model_evidence():
    prepared = fx.prepared()
    assert len(prepared.cases) == 3 and prepared.review_pair_count == 6
    case = prepared.cases[0]
    assert case.current_groups == (('a00000', 'c00000'), ('b00000',))
    review = next(p for p in case.pair_evidence if p.decision == 'REVIEW')
    model = review.model_evidence
    assert model['model'] == 'splink'
    assert model['routing_rule'] == 'CONFLICTING_PERSONAL_CONTACTS_REVIEW'
    assert [c['comparison'] for c in model['comparisons']] == [
        'name_n', 'personal_email_n', 'personal_phone_n', 'dob_usable', 'home_address_n']
    assert model['match_weight'] == pytest.approx(fx.PRIOR_WEIGHT + sum(
        c['match_weight'] for c in model['comparisons']))
    assert 0 < model['match_probability'] < 1


def test_native_bayes_factor_columns_give_the_same_weights():
    explicit, native = fx.prepared(), fx.prepared(native=True)
    for a, b in zip(explicit.cases[0].pair_evidence, native.cases[0].pair_evidence):
        weights = {c['comparison']: c['match_weight'] for c in a.model_evidence['comparisons']}
        for c in b.model_evidence['comparisons']:
            assert c['match_weight'] == pytest.approx(weights[c['comparison']], abs=1e-6)
        levels = {c['comparison']: c['level'] for c in b.model_evidence['comparisons']}
        assert levels['dob_usable'] in ('Missing', 'Level 2')


def row(**changes):
    return fx.decision_row('a1', 'b1', 'REVIEW', 'INSUFFICIENT_EVIDENCE_REVIEW', 'insufficient', []) | changes


@pytest.mark.parametrize('changes, message', [
    ({'match_probability': 1.5}, 'out of range'),
    ({'match_probability': math.nan}, 'finite'),
    ({'match_probability': None}, 'requires a match probability'),
    ({'decision_reason': 'insufficient evidence'}, 'upper-case code'),
    ({'comparison_match_weights': [{'comparison': 'name_n', 'level': 'amelia@example.com', 'match_weight': 1}]},
     'level label'),
    ({'comparison_match_weights': [{'comparison': 'name_n', 'level': 'Exact', 'match_weight': 1}] * 2},
     'Duplicate comparison'),
    ({'comparison_match_weights': [{'comparison': 'name_n', 'value': 'Amelia', 'match_weight': 1}]},
     'Unexpected comparison'),
])
def test_invalid_model_evidence_refused(changes, message):
    with pytest.raises(InvalidDecision, match=message):
        pair_evidence(row(**changes), source_run_id=fx.RUN)


def test_masking_keeps_model_evidence_but_withholds_free_text():
    pair = fx.prepared().cases[0].pair_evidence[0]
    masked = public_pair(pair, masked=True)
    assert masked['model_evidence'] == pair.model_evidence
    assert masked['evidence_reasons'] == [] and masked['decision_explanation'] == '[masked]'


def test_agent_observations_include_probabilistic_evidence_without_null_features():
    observations = pipeline_observations(fx.prepared().cases[0])
    pair = observations['pairs'][0]
    assert pair['probabilistic_model']['routed_by_rule']
    assert len(pair['probabilistic_model']['comparison_match_weights']) == 5
    assert None not in pair['observations'].values()


class Store:
    def __init__(self, cases):
        self.cases = {c.case_id: c for c in cases}

    def get_case(self, case_id):
        return self.cases[case_id]


def api_detail(masked):
    case = fx.prepared().cases[0]
    # Round trip through JSONB, as the live store does.
    stored = load_case(json.loads(json.dumps(asdict(case))))
    app = create_app(store=Store([stored]))
    app.dependency_overrides[authenticated_actor] = lambda: 'steward@example.com'
    with TestClient(app) as client:
        return client.get(f'/api/cases/{case.case_id}?masked={str(masked).lower()}').json()


def test_api_serves_splink_evidence_and_matches_ui_fixture():
    detail = api_detail(masked=False)
    assert all(p['model_evidence']['comparisons'] for p in detail['pair_evidence'])
    # tests/steward/model-evidence.test.mjs renders this exact payload.
    # Regenerate: STEWARD_WRITE_FIXTURE=1 uv run --project apps/steward pytest tests/steward -k ui_fixture
    import os
    if os.environ.get('STEWARD_WRITE_FIXTURE'):
        FIXTURE.parent.mkdir(exist_ok=True)
        FIXTURE.write_text(json.dumps(detail, indent=2, ensure_ascii=False) + '\n')
    assert json.loads(FIXTURE.read_text()) == detail


def test_masked_api_detail_still_shows_weights_and_rule():
    detail = api_detail(masked=True)
    pair = detail['pair_evidence'][0]
    assert pair['model_evidence']['routing_rule'] and pair['evidence_reasons'] == []


class FakeStatements:
    """DESCRIBE DETAIL / HISTORY, LIMIT 0 schema probe and counts for preflight."""
    def __init__(self, columns=None, *, fmt='delta', versions=(0, 1, 2, 3, 4), counts=None):
        spl = [c for c in DECISION_COLUMNS if c not in ('name_ann_similarity', 'address_ann_similarity',
               'name_ai_similarity', 'address_ai_similarity', 'rare_email_exact')]
        self.columns = columns or {
            'operational_source_snapshot': list(SOURCE_COLUMNS),
            'operational_mapping_snapshot': list(MAPPING_COLUMNS),
            'operational_review_evidence_snapshot': spl + ['match_probability', 'match_weight',
                'comparison_match_weights', 'decision_reason', 'model_key']}
        self.fmt, self.versions, self.counts, self.sql = fmt, versions, counts or {}, []

    def run(self, sql, **params):
        self.sql.append(sql)
        table = next(t for t in self.columns if t in sql)
        if sql.startswith('DESCRIBE DETAIL'):
            return ['format', 'name'], [[self.fmt, table]]
        if sql.startswith('DESCRIBE HISTORY'):
            return ['version', 'operation'], [[str(v), 'WRITE'] for v in self.versions]
        if sql.endswith('LIMIT 0'):
            return self.columns[table], []
        return ['count(1)'], [[str(self.counts.get(table, 9))]]


def test_preflight_detects_splink_profile_and_projects_absent_optional_features():
    statements = FakeStatements()
    report = preflight(statements, ReleaseManifest.parse(fx.manifest()))
    assert report['evidence_profile'] == 'splink'
    assert report['model_columns'] == ['match_probability', 'match_weight',
                                       'comparison_match_weights', 'decision_reason']
    assert 'name_ann_similarity' in report['projected_null_columns']
    assert all('VERSION AS OF 3' in s for s in statements.sql if s.startswith('SELECT'))
    reader = SnapshotReader(None, 'w', ReleaseManifest.parse(fx.manifest()), evidence=report)
    select = reader.select_list('decisions')
    assert 'CAST(NULL AS DOUBLE) AS name_ann_similarity' in select
    assert select.endswith('decision_reason') and '*' not in select
    assert 'model_key' not in select


def test_preflight_on_hybrid_columns_selects_nothing_extra():
    statements = FakeStatements(columns={
        'operational_source_snapshot': list(SOURCE_COLUMNS),
        'operational_mapping_snapshot': list(MAPPING_COLUMNS),
        'operational_review_evidence_snapshot': list(DECISION_COLUMNS)})
    report = preflight(statements, ReleaseManifest.parse(fx.manifest()))
    assert report['evidence_profile'] == 'rule_features'
    assert report['model_columns'] == [] and report['projected_null_columns'] == []


@pytest.mark.parametrize('setup, message', [
    (dict(fmt='view'), 'not a regular Delta table'),
    (dict(versions=(0, 1, 2)), 'version 3 is not in the table history'),
    (dict(counts={'operational_mapping_snapshot': 8}), '8 rows at version 3, manifest declares 9'),
])
def test_preflight_refuses_unpinned_or_miscounted_snapshots(setup, message):
    with pytest.raises(InvalidDecision, match=message):
        preflight(FakeStatements(**setup), ReleaseManifest.parse(fx.manifest()))


@pytest.mark.parametrize('column', ['truth_person_id', 'scenario_id', 'expected_decision',
                                    'clerical_match_score', 'is_true_match'])
def test_preflight_refuses_truth_like_columns_anywhere(column):
    statements = FakeStatements()
    statements.columns['operational_source_snapshot'].append(column)
    with pytest.raises(InvalidDecision, match='truth-like columns present: ' + column):
        preflight(statements, ReleaseManifest.parse(fx.manifest()))


def test_preflight_never_waives_dob_provenance():
    statements = FakeStatements()
    statements.columns['operational_review_evidence_snapshot'].remove('left_dob_is_default')
    with pytest.raises(InvalidDecision, match='required columns missing: left_dob_is_default'):
        preflight(statements, ReleaseManifest.parse(fx.manifest()))


def test_truth_detector_ignores_operational_columns():
    assert truth_like_columns([c for spec in SPECS.values() for c in spec[1]]) == []
