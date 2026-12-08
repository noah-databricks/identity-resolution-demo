from dataclasses import replace
import importlib.util
from pathlib import Path
import sys

import pytest

path = Path(__file__).parents[2] / 'apps/steward/domain.py'
spec = importlib.util.spec_from_file_location('steward_domain', path)
d = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = d
spec.loader.exec_module(d)


@pytest.fixture
def case():
    return d.ReviewCase('c1', 'run1', 1,
        tuple(d.IdentityRecord(k, 'Bookings', k, name='Guest '+k) for k in ('a','b','c')),
        (('a',),('b',),('c',)), (('a','c'),))


def proposal(case, **kwargs):
    p = d.Proposal('p1', case.case_id, case.version, case.fingerprint, 'PARTITION',
        (('a','b'),('c',)), 'Personal context supports two guests', ('phone',),
        'agent', 'reviewer', 'trace1')
    return replace(p, **kwargs)


def test_valid_partition_and_exact_confirmation(case):
    p = proposal(case)
    d.authorize_apply(case, p, mode='confirm', actor='reviewer', confirmed_digest=p.confirmation_digest)


@pytest.mark.parametrize('groups', [(('a','b'),), (('a','a'),('b','c')), (('a','b','x'),('c',)), ((),('a','b','c'))])
def test_no_dropped_repeated_invented_or_empty_groups(case, groups):
    with pytest.raises(d.InvalidDecision):
        d.validate_proposal(case, proposal(case, groups=groups))


def test_pipeline_conflict_is_advisory_in_auto_and_confirm_modes(case):
    p = proposal(case, action='MERGE', groups=(('a','b','c'),),
                 rationale='Personal evidence supports one guest despite differing source values')
    d.authorize_apply(case, p, mode='auto', actor='reviewer')
    d.authorize_apply(case, p, mode='confirm', actor='reviewer', confirmed_digest=p.confirmation_digest)


def test_stale_version_and_changed_evidence(case):
    p=proposal(case)
    with pytest.raises(d.StaleDecision):
        d.validate_proposal(replace(case, version=2), p)
    with pytest.raises(d.StaleDecision):
        d.validate_proposal(replace(case, source_run_id='run2'), p)


def test_confirmed_payload_cannot_change(case):
    p=proposal(case)
    with pytest.raises(d.InvalidDecision, match='exact displayed'):
        d.authorize_apply(case, replace(p, rationale='changed'), mode='confirm', actor='reviewer', confirmed_digest=p.confirmation_digest)


def test_auto_requires_agent_and_trace(case):
    d.authorize_apply(case, proposal(case), mode='auto', actor='reviewer')
    for update in ({'trace_id':None}, {'origin':'human'}):
        with pytest.raises(d.InvalidDecision):
            d.authorize_apply(case, proposal(case, **update), mode='auto', actor='reviewer')


def test_defer_preserves_membership(case):
    d.validate_proposal(case, proposal(case, action='DEFER', groups=case.current_groups))
    with pytest.raises(d.InvalidDecision):
        d.validate_proposal(case, proposal(case, action='DEFER'))


def test_server_masking_excludes_values():
    record=d.IdentityRecord('r','Booking','1','Emily','emily@example.com','123','1992-01-01','Main St')
    masked=d.public_record(record, masked=True)
    assert masked['record_key']=='r'
    assert all(masked[f]=='[masked]' for f in ('name','email','phone','date_of_birth','address'))
    assert d.public_record(record, masked=False)['name']=='Emily'


def test_golden_fields_are_group_scoped_and_confirmation_bound(case):
    p = proposal(case, golden_fields=({'name':'b'}, {'name':'c'}))
    d.validate_proposal(case, p)
    changed = replace(p, golden_fields=({'name':'a'}, {'name':'c'}))
    assert changed.confirmation_digest != p.confirmation_digest
    with pytest.raises(d.InvalidDecision):
        d.authorize_apply(case, changed, mode='confirm', actor='reviewer',
                          confirmed_digest=p.confirmation_digest)


@pytest.mark.parametrize('choices', [({'name':'c'}, {'name':'c'}),
    ({'unknown':'a'}, {}), ({'email':'a'}, {}), ({'name':'a'},)])
def test_invalid_golden_choices_rejected(case, choices):
    with pytest.raises(d.InvalidDecision):
        d.validate_proposal(case, proposal(case, golden_fields=choices))


def test_defer_cannot_change_golden_fields(case):
    with pytest.raises(d.InvalidDecision):
        d.validate_proposal(case, proposal(case, action='DEFER', groups=case.current_groups,
                                          golden_fields=({'name':'a'}, {}, {})))
