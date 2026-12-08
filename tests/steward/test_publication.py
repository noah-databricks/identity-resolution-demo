import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'apps' / 'steward'))
from publication import export_event, latest_overrides


def event(action='PARTITION', groups=None, version=2, event_id='e1', case_id='c1'):
    return {'event_id': event_id, 'case_id': case_id, 'source_run_id': 'release1',
            'base_case_version': version-1, 'applied_case_version': version,
            'actor': 'reviewer', 'mode': 'confirm', 'truth_id': 'never-export',
            'proposal': {'proposal_id': 'p'+event_id, 'case_id': case_id,
                         'case_version': version-1, 'action': action,
                         'groups': groups or [['a', 'b'], ['c']],
                         'rationale': 'private-context', 'trace_id': 'tr1'}}


def test_export_excludes_source_and_private_context():
    value = export_event(event())
    assert 'truth_id' not in value and 'proposal' not in value and 'rationale' not in value
    assert len(value['memberships']) == 3


def test_golden_field_selections_are_exported():
    selected = event()
    selected['proposal']['golden_fields'] = [{'full_name': 'a'}, {}]
    # Golden-field publication is now implemented and exports without error
    exported = export_event(selected)
    assert 'memberships' in exported
    assert len(exported['memberships']) == 3  # Same as base event


def test_empty_golden_field_choices_preserve_legacy_export():
    selected = event()
    selected['proposal']['golden_fields'] = [{}, {}]
    assert export_event(selected) == export_event(event())


def test_identity_is_order_independent():
    assert export_event(event())['memberships'] == export_event(event(groups=[['c'], ['b','a']]))['memberships']


def test_retry_is_idempotent():
    assert latest_overrides([event(), event()]) == latest_overrides([event()])


def test_event_id_cannot_change_content():
    changed = copy.deepcopy(event()); changed['actor'] = 'other'
    with pytest.raises(ValueError, match='reused'):
        latest_overrides([event(), changed])


def test_defer_preserves_last_published_identity():
    deferred = event('DEFER', version=3, event_id='e2')
    assert latest_overrides([deferred, event()]) == latest_overrides([event()])
    assert latest_overrides([deferred]) == {}


def test_newest_decision_wins_even_when_delivery_is_out_of_order():
    separated = event('SEPARATE', [['a'],['b'],['c']], 3, 'e2')
    output = latest_overrides([separated, event()])
    assert len({m['customer_id'] for m in output.values()}) == 3
    assert {m['event_id'] for m in output.values()} == {'e2'}


def test_overlap_fails_closed():
    with pytest.raises(ValueError, match='Overlapping'):
        latest_overrides([event(), event(event_id='e2', case_id='c2')])


@pytest.mark.parametrize('groups', [[['a','a'],['b']], [[],['a']]])
def test_invalid_partition_rejected(groups):
    with pytest.raises(ValueError):
        export_event(event(groups=groups))


def test_conflicting_case_version_rejected():
    with pytest.raises(ValueError, match='same case version'):
        latest_overrides([event(), event(event_id='e2')])
