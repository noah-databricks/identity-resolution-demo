from dataclasses import asdict
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / 'apps/steward'))
from domain import InvalidDecision, validate_partition
from integration import prepare_import
from source_adapter import FLAGS, SIMILARITIES


def source(k):
    return {'record_key':k, 'source_system':'Bookings', 'source_record_id':k, 'full_name':'Guest ' + k}


def mapping(k, customer=None, provisional=None, review=False):
    return dict(record_key=k, resolution_run_id='run', customer_id=customer or k,
                provisional_customer_id=provisional, cluster_requires_review=review)


def decision(a, b, action='REVIEW', **features):
    return dict.fromkeys(FLAGS, 0) | dict.fromkeys(SIMILARITIES, None) | dict(
        left_record_key=a, right_record_key=b, resolution_run_id='run',
        resolver_version='v2.3', decision=action, evidence_score=.5,
        candidate_routes=['ANN'], evidence_reasons=[], safeguards_triggered=[],
        decision_explanation=None) | features


def prepare(sources=None, mappings=None, pairs=None, **kwargs):
    return prepare_import(source_run_id='run',
        sources=sources if sources is not None else [source(k) for k in 'abcd'],
        mappings=mappings if mappings is not None else [mapping(k) for k in 'abcd'],
        decisions=lambda: iter(pairs if pairs is not None else [decision('a','b')]), **kwargs)


def test_case_closure_includes_existing_memberships_and_reject_evidence():
    result = prepare(mappings=[mapping('a','one','p',True), mapping('b',provisional='p'),
                              mapping('c','one'), mapping('d')],
        pairs=[decision('a','b'), decision('a','c','AUTO_MATCH'),
               decision('b','c','REJECT', valid_dob_contradiction=1), decision('c','d','REJECT')])
    assert len(result.cases) == 1
    case = result.cases[0]
    assert [r.record_key for r in case.records] == ['a','b','c']
    assert case.current_groups == (('a','c'), ('b',))
    assert len(case.pair_evidence) == 3
    assert case.cannot_link == (('b','c'),)
    # Contradictions remain available as evidence but do not veto stewardship.
    validate_partition(case, (('a','b','c'),))


def test_review_edges_do_not_create_transitive_operational_cases():
    result = prepare(pairs=[decision('a','b'), decision('b','c')])
    assert result.cases == ()
    assert result.review_pair_count == 0


def test_quarantine_expands_full_provisional_component_without_review_edges():
    result = prepare(mappings=[mapping('a',provisional='p',review=True),
        mapping('b',provisional='p'), mapping('c'), mapping('d')],
        pairs=[decision('a','b','REJECT',valid_dob_contradiction=1)])
    assert len(result.cases[0].records) == 2


def test_large_components_are_reported_never_truncated():
    result = prepare(mappings=[mapping('a',provisional='p',review=True),
        mapping('b',provisional='p'),mapping('c',provisional='p'),mapping('d')],
        pairs=[decision('a','b'),decision('b','c')], max_case_records=2)
    assert result.cases == ()
    assert result.oversized_components == (('a','b','c'),)
    assert result.summary()['excluded_records'] == 3


def test_idempotent_under_source_and_mapping_order():
    mappings=[mapping('a',provisional='p',review=True),mapping('b',provisional='p'),mapping('c'),mapping('d')]
    a = prepare(mappings=mappings)
    b = prepare(sources=[source(k) for k in 'dcba'], mappings=list(reversed(mappings)))
    assert a.fingerprint == b.fingerprint
    assert asdict(a) == asdict(b)


@pytest.mark.parametrize('kwargs', [
    {'mappings':[mapping('a')]},
    {'mappings':[mapping(k) for k in 'abc']+[mapping('d') | {'resolution_run_id':'other'}]},
    {'sources':[source(k) for k in 'abcda']},
    {'pairs':[decision('a','b'),decision('a','b')]},
    {'pairs':[decision('a','z')]},
])
def test_incomplete_or_inconsistent_snapshot_fails(kwargs):
    with pytest.raises(InvalidDecision):
        prepare(**kwargs)


def test_mutating_decision_iterator_rejected():
    calls = 0
    def decisions():
        nonlocal calls
        calls += 1
        return iter([decision('a','b', evidence_score=calls * .1)])
    with pytest.raises(InvalidDecision, match='changed between reads'):
        prepare_import(source_run_id='run', sources=[source(k) for k in 'ab'],
            mappings=[mapping(k) for k in 'ab'], decisions=decisions)


def test_cross_component_review_pair_joins_both_components_into_one_case():
    result = prepare(mappings=[mapping('a','one','p',True), mapping('b','one','p',True),
                               mapping('c','two'), mapping('d','two')],
        pairs=[decision('a','b','AUTO_MATCH'), decision('b','c'), decision('c','d','AUTO_MATCH')])
    assert len(result.cases) == 1
    case = result.cases[0]
    assert [r.record_key for r in case.records] == ['a','b','c','d']
    assert case.current_groups == (('a','b'), ('c','d'))
    assert {(p.left_record_key, p.right_record_key) for p in case.pair_evidence} == {
        ('a','b'), ('b','c'), ('c','d')}
    assert result.review_pair_count == 1
    assert result.cross_component_review_pairs == 1
    assert result.summary()['cross_component_review_pairs'] == 1


def test_cross_component_linkage_is_one_hop_not_transitive():
    # b-c pulls c's component in; c-d is between two unquarantined components.
    result = prepare(mappings=[mapping('a','one','p',True), mapping('b','one','p',True),
                               mapping('c'), mapping('d')],
        pairs=[decision('b','c'), decision('c','d')])
    assert [r.record_key for r in result.cases[0].records] == ['a','b','c']
    assert result.cross_component_review_pairs == 1
    assert result.unscoped_review_pairs == 1


def test_two_quarantined_components_linked_by_review_pair_become_one_case():
    result = prepare(mappings=[mapping('a',provisional='p',review=True), mapping('b',provisional='p'),
                               mapping('c',provisional='q',review=True), mapping('d',provisional='q')],
        pairs=[decision('a','b','REJECT'), decision('b','c'), decision('c','d','REJECT')])
    assert len(result.cases) == 1
    assert len(result.cases[0].records) == 4


def test_cross_component_join_still_fails_closed_when_oversized():
    result = prepare(mappings=[mapping('a',provisional='p',review=True), mapping('b',provisional='p'),
                               mapping('c',provisional='q'), mapping('d',provisional='q')],
        pairs=[decision('b','c')], max_case_records=3)
    assert result.cases == ()
    assert result.oversized_components == (('a','b','c','d'),)


def test_release_without_cross_component_pairs_keeps_original_fingerprint():
    from integration import PreparedImport
    result = prepare(mappings=[mapping('a',provisional='p',review=True),
        mapping('b',provisional='p'), mapping('c'), mapping('d')])
    legacy = asdict(result)
    del legacy['cross_component_review_pairs'], legacy['unscoped_review_pairs']
    for case in legacy['cases']:
        del case['golden_fields']  # predates golden-field survivorship
        for pair in case['pair_evidence']:
            del pair['model_evidence']  # predates probabilistic model evidence
    from domain import digest
    assert result.fingerprint == digest(legacy)
    assert isinstance(result, PreparedImport)
