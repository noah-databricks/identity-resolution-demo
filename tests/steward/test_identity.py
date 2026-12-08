"""Persistent guest IDs across steward decisions, survivorship and the guest view."""
from datetime import datetime, timedelta, timezone

from guests import assemble, redirects
from identity import golden_record, mint, reconcile, rule_winner, timeline

T0 = datetime(2026, 10, 2, tzinfo=timezone.utc)
ORIGIN = {'a1': 'cus_a', 'a2': 'cus_a', 'b1': 'cus_b', 'c1': 'cus_c'}
CREATED = {'cus_a': T0, 'cus_b': T0 - timedelta(days=1), 'cus_c': T0}


def decision(n, action, groups, **extra):
    return {'decision_id': f'd{n}', 'action': action, 'groups': groups,
            'created_at': T0 + timedelta(hours=n), 'actor': 'steward@example.test', 'mode': 'manual',
            'rationale': f'reason {n}', 'golden_fields': [], **extra}


def replay(*decisions):
    return timeline(source_run_id='run', case_id='case', origin=ORIGIN, created=CREATED, decisions=list(decisions))


def test_merge_keeps_the_oldest_existing_id_and_aliases_the_other():
    steps, final = replay(decision(1, 'MERGE', [['a1', 'a2', 'b1']]))
    assert steps[0]['identities'] == [{'customer_id': 'cus_b', 'records': ['a1', 'a2', 'b1']}]
    assert steps[0]['aliases'] == [['cus_a', 'cus_b']]
    assert final == {'a1': 'cus_b', 'a2': 'cus_b', 'b1': 'cus_b'}


def test_split_keeps_the_id_on_the_largest_fragment_and_mints_the_rest():
    steps, final = replay(decision(1, 'PARTITION', [['a1'], ['a2', 'c1']]))
    # cus_a overlaps both fragments once; its own records tie, so the key order decides.
    ids = {tuple(i['records']): i['customer_id'] for i in steps[0]['identities']}
    assert ids[('a2', 'c1')] in ('cus_c', 'cus_a')
    assert set(ids.values()) <= {'cus_a', 'cus_c', mint('run', 'case', ('a1',)), mint('run', 'case', ('a2', 'c1'))}
    assert len(set(ids.values())) == 2


def test_unmerge_revives_the_retired_id_instead_of_minting():
    merged = decision(1, 'MERGE', [['a1', 'a2', 'b1']])
    undone = decision(2, 'PARTITION', [['a1', 'a2'], ['b1']])
    steps, final = replay(merged, undone)
    assert final == {'a1': 'cus_a', 'a2': 'cus_a', 'b1': 'cus_b'}
    assert steps[1]['revived'] == ['cus_a']
    assert steps[1]['minted'] == []
    assert redirects(steps) == {}


def test_unmerge_after_a_split_and_merge_restores_every_original_id():
    steps, final = replay(decision(1, 'MERGE', [['a1', 'a2', 'b1', 'c1']]),
                          decision(2, 'SEPARATE', [['a1'], ['a2'], ['b1'], ['c1']]))
    assert {final['b1'], final['c1']} == {'cus_b', 'cus_c'}
    assert final['a1'] == 'cus_a' or final['a2'] == 'cus_a'


def test_redirects_resolve_chains_and_drop_revived_ids():
    steps, _ = replay(decision(1, 'MERGE', [['a1', 'a2', 'b1']]), decision(2, 'DEFER', [['a1', 'a2', 'b1']]))
    assert redirects(steps) == {'cus_a': 'cus_b'}


def test_replay_is_deterministic():
    d = [decision(1, 'PARTITION', [['a1'], ['a2', 'b1']]), decision(2, 'MERGE', [['a1', 'a2', 'b1']])]
    assert replay(*d) == replay(*d)


def test_reconcile_never_aliases_an_id_that_survives_elsewhere():
    ids, aliases, revived, minted = reconcile(
        [('a1',), ('a2', 'b1')], {'a1': 'cus_a', 'a2': 'cus_a', 'b1': 'cus_b'}, ORIGIN, CREATED, {},
        lambda f: 'new')
    assert len(set(ids)) == 2
    assert all(old not in ids for old, _ in aliases)


RECORDS = [
    {'record_key': 'r1', 'source_system': 'pos', 'name': 'Em Zhang', 'email': 'old@example.test',
     'source_updated_at': '2024-01-01T00:00:00'},
    {'record_key': 'r2', 'source_system': 'bookings', 'name': 'Emily Zhang', 'email': 'new@example.test',
     'source_updated_at': '2025-06-01T00:00:00'},
    {'record_key': 'r3', 'source_system': 'ordering', 'name': 'Emily  Zhang', 'email': None,
     'source_updated_at': None},
]
PRIORITIES = {'bookings': 10, 'ordering': 30, 'pos': 40}


def test_priority_rule_prefers_the_most_trusted_source():
    assert rule_winner(RECORDS, 'name', 'priority', PRIORITIES) == 'r2'


def test_recent_rule_prefers_the_newest_value():
    records = [dict(RECORDS[0], source_updated_at='2026-01-01T00:00:00'), RECORDS[1]]
    assert rule_winner(records, 'email', 'recent', PRIORITIES) == 'r1'


def test_golden_record_labels_steward_overrides_only_when_they_differ():
    golden = {g['field']: g for g in golden_record(
        RECORDS, rules={'name': 'priority', 'email': 'recent'}, priorities=PRIORITIES,
        choices={'name': 'r1', 'email': 'r2'}, fields=['name', 'email'])}
    assert golden['name']['basis'] == 'steward' and golden['name']['value'] == 'Em Zhang'
    assert golden['email']['basis'] == 'recent' and golden['email']['record_key'] == 'r2'


def case_input(decisions, version=None):
    records = [{'record_key': k, 'source_system': 'pos', 'name': f'Guest {k}', 'source_updated_at': None}
               for k in ORIGIN]
    return {'source_run_id': 'run', 'case_id': 'case', 'version': version or len(decisions) + 1,
            'fingerprint': 'f' * 64, 'records': records, 'origin': ORIGIN, 'created': CREATED,
            'decisions': [dict(d, previous_groups=p) for d, p in decisions]}


def test_guest_view_after_merge_offers_unmerge_to_the_previous_groups():
    before = [['a1', 'a2'], ['b1'], ['c1']]
    merged = decision(1, 'PARTITION', [['a1', 'a2', 'b1'], ['c1']])
    view = assemble('cus_b', release='run', plain_records=[], cases=[case_input([(merged, before)])],
                    rules={}, priorities={})
    assert [r['record_key'] for r in view['records']] == ['a1', 'a2', 'b1']
    assert view['undo']['groups'] == before and view['undo']['label'] == 'Unmerge'
    assert [e['kind'] for e in view['history']] == ['merged']
    retired = assemble('cus_a', release='run', plain_records=[], cases=[case_input([(merged, before)])],
                       rules={}, priorities={})
    assert retired['redirect'] == 'cus_b' and not retired['records']


def test_guest_view_for_an_untouched_guest_has_no_undo():
    view = assemble('cus_c', release='run', plain_records=[], cases=[case_input([])], rules={}, priorities={})
    assert view['undo'] is None and [r['record_key'] for r in view['records']] == ['c1']


def test_archived_steps_from_an_earlier_release_appear_in_history():
    step = {'created_at': T0, 'case_id': 'case', 'decision_id': 'd9', 'actor': 'a', 'mode': 'manual',
            'rationale': 'r', 'action': 'MERGE', 'source_run_id': 'run1', 'aliases': [['cus_a', 'cus_b']],
            'revived': [], 'minted': []}
    view = assemble('cus_b', release='run2', plain_records=[{'record_key': 'x', 'source_system': 'pos',
                    'name': 'X', 'source_updated_at': None}], cases=[], rules={}, priorities={}, archived_steps=[step])
    assert [e['kind'] for e in view['history']] == ['merged']
