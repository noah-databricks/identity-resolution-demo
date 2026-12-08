from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parents[2] / 'apps/steward'))
from presentation import public_event, public_proposal


def test_masked_tool_output_withholds_arbitrary_pii_not_just_known_fields():
    payload = {'tool': 'get_case_context', 'output': {'notes': 'Contact Alice at 0412345678'},
               'input': {'email': 'alice@example.test'}}
    result = public_event('tool_result', payload, masked=True)
    assert result == {'tool': 'get_case_context', 'content_masked': True}
    assert public_event('tool_result', payload, masked=False) == payload
    assert 'output' in payload


def test_unknown_tool_and_event_fail_closed():
    assert public_event('tool_result', {'tool': 'Alice'}, masked=True)['tool'] == 'tool'
    assert public_event('unknown', {'notes': 'Alice'}, masked=True) == {'content_masked': True}
    assert public_event('failed', {'code': 'Alice'}, masked=True) == {'code': 'REVIEW_FAILED'}


def test_proposal_masks_prose_and_refs_without_mutating_stored_object():
    value = {'groups': [['a']], 'rationale': 'Alice has the same phone', 'evidence_refs': ['Alice phone']}
    masked = public_proposal(value, masked=True)
    assert masked == {'groups': [['a']], 'rationale': '[masked]', 'evidence_refs': []}
    assert value['rationale'] != '[masked]'
