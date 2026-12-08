from dataclasses import asdict
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / 'apps/steward'))
from domain import IdentityRecord, InvalidDecision, ReviewCase, public_pair, validate_partition
from source_adapter import FLAGS, SIMILARITIES, pair_evidence
from store import load_case


def row():
    return dict.fromkeys(FLAGS, 0) | dict.fromkeys(SIMILARITIES, None) | {
        'resolution_run_id': 'run', 'resolver_version': 'v2.3',
        'left_record_key': 'a', 'right_record_key': 'b', 'decision': 'REVIEW',
        'evidence_score': 0.5, 'candidate_routes': ['ANN_ADDRESS'],
        'evidence_reasons': ['Potential Emily'], 'safeguards_triggered': [],
        'decision_explanation': 'Contact Emily for more information'}


def case(pair):
    return ReviewCase('c', 'run', 1,
        (IdentityRecord('a', 's', '1'), IdentityRecord('b', 's', '2')),
        (('a',), ('b',)), pair_evidence=(pair,))


def test_evidence_roundtrip_and_server_masking():
    pair = pair_evidence(row(), source_run_id='run')
    c = case(pair)
    assert load_case(asdict(c)) == c
    assert load_case(asdict(c)).fingerprint == c.fingerprint
    masked = public_pair(pair, masked=True)
    assert masked['decision_explanation'] == '[masked]'
    assert masked['evidence_reasons'] == []
    assert masked['evidence_score'] == .5
    assert public_pair(pair, masked=False)['decision_explanation'].startswith('Contact Emily')


def test_pair_dob_conflict_is_observation_not_identity_veto():
    pair = pair_evidence(row() | {'valid_dob_contradiction': 1}, source_run_id='run')
    validate_partition(case(pair), (('a', 'b'),))
    validate_partition(case(pair), (('a',), ('b',)))


def test_default_dob_is_not_manufactured_into_conflict():
    pair = pair_evidence(row() | {'left_dob_is_default': 1}, source_run_id='run')
    assert dict(pair.features)['valid_dob_contradiction'] == 0
    assert dict(pair.features)['left_dob_is_default'] == 1
    assert dict(pair.features)['name_ai_similarity'] is None


@pytest.mark.parametrize('changes', [
    {'resolution_run_id': 'newer-run'}, {'left_record_key': 'b'},
    {'name_similarity': float('nan')}, {'valid_dob_contradiction': None},
    {'valid_dob_contradiction': 1, 'left_dob_is_default': 1},
    {'valid_dob_contradiction': 1, 'valid_dob_exact': 1},
    {'evidence_score': float('inf')}, {'rare_email_exact': 2},
])
def test_invalid_or_mixed_evidence_rejected(changes):
    with pytest.raises(InvalidDecision):
        pair_evidence(row() | changes, source_run_id='run')


def test_no_extra_metadata_reaches_contract():
    assert pair_evidence(row() | {'unexpected_truth': 'secret'}, source_run_id='run') == pair_evidence(row(), source_run_id='run')
