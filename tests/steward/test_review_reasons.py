"""Why a case is in review, Splink level labels, and the review-context import plan."""
from pathlib import Path
import importlib.util
import json
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parents[2] / 'apps/steward'))
from api import authenticated_actor, create_app
from domain import IdentityRecord, PairEvidence, ReviewCase
from import_review_context import plan
from review_reasons import COMPARISON_LEVELS, derive, label_pairs, level_label, reason_codes, tags

# Splink v4.0 comparison levels as the resolver release defines them
# (resolution/splink_v4/model.py label_for_charts; the same lists are stored in
# resolution_splink_v4.model_artifacts.settings_json for the release model).
SPEC = {
    'name_n': ['Missing', 'Exact', 'Normalised edit similarity >= 0.9', 'Normalised edit similarity >= 0.75', 'Disagree'],
    'home_address_n': ['Missing', 'Exact', 'Normalised edit similarity >= 0.9', 'Normalised edit similarity >= 0.75', 'Disagree'],
    'personal_email_n': ['Missing', 'Exact', 'Disagree'],
    'personal_phone_n': ['Missing', 'Exact', 'Disagree'],
    'dob_usable': ['Missing', 'Exact', 'Disagree'],
}
RESOLVER = Path(__file__).parents[2] / 'resolution/splink_v4/model.py'


def splink_gammas(labels):
    """Splink numbering: the null level is -1, the rest count down to 0."""
    rest = labels[1:]
    return {-1: labels[0], **{len(rest) - 1 - i: label for i, label in enumerate(rest)}}


def test_v4_level_labels_follow_the_model_spec_numbering():
    assert set(COMPARISON_LEVELS['splink-v4.0']) == set(SPEC)
    for comparison, labels in SPEC.items():
        for gamma, splink_label in splink_gammas(labels).items():
            stored = 'Missing' if gamma == -1 else 'Disagree' if gamma == 0 else f'Level {gamma}'
            label, detail = level_label('splink-v4.0', comparison, stored)
            assert detail == splink_label, (comparison, gamma)
            assert label and '—' not in label
    assert level_label('splink-v4.0', 'name_n', 'Level 2') == ('Close spelling (90%+ similar)',
                                                               'Normalised edit similarity >= 0.9')
    assert level_label('splink-v4.0', 'dob_usable', 'Level 1')[0] == 'Exact'


@pytest.mark.skipif(not RESOLVER.exists(), reason='resolver package not present')
def test_v4_spec_copy_matches_the_resolver_release_source():
    spec = importlib.util.spec_from_file_location('splink_v4_model', RESOLVER)
    model = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(model)
    fuzzy = {'name_n', 'home_address_n'}
    for comparison, labels in SPEC.items():
        levels = model.comparison(comparison, fuzzy=comparison in fuzzy)['comparison_levels']
        assert [level['label_for_charts'] for level in levels] == labels


def test_unknown_model_or_explicit_labels_are_left_alone():
    assert level_label('splink-v9', 'name_n', 'Level 2') is None
    assert level_label(None, 'name_n', 'Level 2') is None
    assert level_label('splink-v4.0', 'name_n', 'Exact') is None
    pairs = [{'model_evidence': {'comparisons': [{'comparison': 'name_n', 'level': 'Level 3'},
                                                 {'comparison': 'other', 'level': 'Level 1'}]}}]
    label_pairs(pairs, 'splink-v4.0')
    first, second = pairs[0]['model_evidence']['comparisons']
    assert first['level_label'] == 'Exact' and 'level_label' not in second


def features(**on):
    names = ('rare_email_exact', 'rare_phone_exact', 'shared_email_exact', 'shared_phone_exact',
             'home_address_exact', 'name_exact', 'given_name_exact', 'family_name_exact',
             'home_postcode_exact', 'valid_dob_exact', 'valid_dob_contradiction', 'left_dob_is_default',
             'right_dob_is_default', 'personal_email_disagrees', 'personal_phone_disagrees')
    values = [(n, int(on.get(n, 0))) for n in names]
    return values + [('name_similarity', on.get('name_similarity', 0.5)),
                     ('address_similarity', on.get('address_similarity', 0.2))]


def pair(left, right, decision='REVIEW', p=0.99995, rule='INSUFFICIENT_EVIDENCE_REVIEW', dob='Level 1', **on):
    return {'left_record_key': left, 'right_record_key': right, 'decision': decision,
            'evidence_score': p, 'features': features(**on), 'safeguards_triggered': [],
            'model_evidence': {'match_probability': p, 'routing_rule': rule,
                               'comparisons': [{'comparison': 'dob_usable', 'level': dob}]}}


def case(*pairs, groups=(('a', 'b'),), case_id='review-1'):
    return {'case_id': case_id, 'current_groups': [list(g) for g in groups], 'pair_evidence': list(pairs),
            'records': [{'record_key': k, 'name': 'Jessica Price'} for g in groups for k in g]}


def test_high_probability_review_pair_explains_the_missing_corroboration():
    result = derive(case(pair('a', 'b', valid_dob_exact=1, home_address_exact=1, name_similarity=0.92)))
    (reason,) = result['reasons']
    assert reason['tag'] == 'No personal contact'
    assert reason['detail'].startswith('1 pair scored >99.9% match probability, but a score alone does not merge')
    assert reason['facts'] == ['Agrees on close name spelling, birth date and home address.',
                               'Not established: names are not identical; no shared personal email or phone.']
    assert reason['records'] == ['a', 'b'] and result['notes'] == []
    assert tags(reason_codes(case(pair('a', 'b', name_similarity=0.92, valid_dob_exact=1)))) == [
        'No personal contact', 'Name not exact']


def test_missing_birth_date_shared_contact_and_multiple_guests():
    c = case(pair('a', 'b', name_exact=1, shared_phone_exact=1, dob='Missing', p=0.8),
             pair('a', 'c', name_exact=1, dob='Missing', p=0.6), groups=(('a',), ('b', 'c')))
    result = derive(c)
    (reason,) = result['reasons']
    assert reason['detail'].startswith('2 pairs scored 60% to 80% match probability')
    assert 'Strongest pair agrees on exact name.' in reason['facts']
    assert 'a birth date is missing' in reason['facts'][1] and 'also used by other people' in reason['facts'][1]
    assert result['notes'] == ['The resolver currently holds these records as 2 separate guests.']
    assert tags(reason_codes(c)) == ['No personal contact', 'Birth date missing']


def test_graph_withheld_links_explain_cases_without_review_pairs():
    links = [{'record_key': 'a', 'other_record_key': 'x', 'reason': 'COMPONENT_DOB_CONFLICT',
              'match_probability': 0.97, 'other_case_id': 'review-2', 'other_deferred': False},
             {'record_key': 'b', 'other_record_key': 'y', 'reason': 'COMPONENT_CANNOT_LINK',
              'match_probability': 0.9999, 'other_case_id': None, 'other_deferred': True}]
    c = case(pair('a', 'b', decision='AUTO_MATCH', rule='PERSONAL_CONTACT_AND_NAME'))
    reasons = derive(c, links)['reasons']
    assert [r['code'] for r in reasons] == ['COMPONENT_DOB_CONFLICT', 'COMPONENT_CANNOT_LINK']
    assert reasons[0]['title'] == 'A likely link was blocked: birth dates would conflict'
    assert 'to another case in this queue as a match (97%)' in reasons[0]['detail']
    assert reasons[0]['other_cases'] == ['review-2'] and reasons[0]['records'] == ['a']
    assert 'held outside the queue (too large to import)' in reasons[1]['detail']
    assert tags(reason_codes(c, links)) == ['Birth dates conflict', 'Cannot-link conflict']
    inside = [{**links[0], 'other_case_id': 'review-1'}]
    assert 'another guest group in this case' in derive(c, inside)['reasons'][0]['detail']


def test_nothing_to_explain_is_said_plainly_and_no_record_values_leak():
    result = derive(case())
    assert result['reasons'][0]['code'] == 'UNSPECIFIED'
    explained = json.dumps(derive(case(pair('a', 'b', valid_dob_exact=1))))
    assert 'Jessica' not in explained and '—' not in explained


def link_rows():
    return [('a', 'x', 'COMPONENT_DOB_CONFLICT', 0.9), ('b', 'z', 'COMPONENT_CANNOT_LINK', None)]


def test_import_plan_places_each_link_end_and_counts():
    cases = {'review-1': case(pair('a', 'b')), 'review-2': case(groups=(('x',),), case_id='review-2')}
    rows, summary = plan(cases, link_rows(), {'z': 'deferred-case'})
    assert rows['review-1'][0][0]['other_case_id'] == 'review-2'
    assert rows['review-1'][0][1]['other_deferred'] is True
    assert rows['review-2'][0][0]['other_case_id'] == 'review-1'
    assert rows['review-1'][1][:3] == ['COMPONENT_DOB_CONFLICT', 'COMPONENT_CANNOT_LINK', 'INSUFFICIENT_EVIDENCE_REVIEW']
    assert summary['graph_links'] == 2 and summary['cases_with_graph_links'] == 2 and summary['unplaced_links'] == 0


def test_import_plan_refuses_unplaced_or_unknown_links():
    cases = {'review-1': case(pair('a', 'b'))}
    with pytest.raises(ValueError, match='touch neither'):
        plan(cases, [('p', 'q', 'COMPONENT_DOB_CONFLICT', 0.9)], {})
    with pytest.raises(ValueError, match='Unknown graph check'):
        plan(cases, [('a', 'q', 'SOMETHING_ELSE', 0.9)], {})


class Store:
    def __init__(self):
        review = PairEvidence('a', 'b', 'release', 'splink-v4.0-p4', 'REVIEW', 0.9999,
            tuple(features(valid_dob_exact=1, name_similarity=0.95)), (), (), ('SHARED_CONTEXT_NOT_IDENTITY',),
            'REVIEW: INSUFFICIENT_EVIDENCE_REVIEW',
            {'model': 'splink', 'match_probability': 0.9999, 'match_weight': 12.0, 'routing_rule': 'INSUFFICIENT_EVIDENCE_REVIEW',
             'comparisons': [{'comparison': 'name_n', 'level': 'Level 2', 'match_weight': 9.0},
                             {'comparison': 'dob_usable', 'level': 'Level 1', 'match_weight': 8.0}]})
        self.case = ReviewCase('case', 'release', 1,
            (IdentityRecord('a', 'pos', 'a', name='Private Guest'), IdentityRecord('b', 'pos', 'b', name='Private Guest')),
            (('a',), ('b',)), pair_evidence=(review,))

    def get_case(self, key):
        return self.case

    def review_context(self, case):
        return {'model_version': 'splink-v4.0', 'graph_links': [], 'graph_checks_imported': True}

    def list_cases(self, **kwargs):
        return [{'case': self.case, 'status': 'REVIEW', 'pipeline_confidence': 0.9999, 'imported_at': None,
                 'updated_at': None, 'confidence_kind': 'match_probability',
                 'review_codes': ['INSUFFICIENT_EVIDENCE_REVIEW', 'NAME_NOT_EXACT', 'NO_PERSONAL_CONTACT']}]

    def count_cases(self, **kwargs):
        return 1


@pytest.mark.parametrize('masked', [True, False])
def test_api_explains_the_case_and_labels_levels_in_both_masking_modes(masked):
    app = create_app(store=Store())
    app.dependency_overrides[authenticated_actor] = lambda: 'steward@example.com'
    with TestClient(app) as client:
        detail = client.get(f'/api/cases/case?masked={str(masked).lower()}').json()
        queue = client.get(f'/api/cases?masked={str(masked).lower()}').json()
    explain = detail['review_reasons']
    assert explain['reasons'][0]['tag'] == 'No personal contact' and explain['graph_checks_imported']
    # Safeguard codes are hidden from masked pairs but still explain the case.
    assert any('household or work contact' in n for n in explain['notes'])
    levels = detail['pair_evidence'][0]['model_evidence']['comparisons']
    assert [c['level_label'] for c in levels] == ['Close spelling (90%+ similar)', 'Exact']
    assert 'Private Guest' not in json.dumps(explain)
    assert queue['items'][0]['review_tags'] == ['No personal contact', 'Name not exact']
    assert 'review_codes' not in queue['items'][0]
