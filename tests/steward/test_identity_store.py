"""Persistent guest IDs through the Lakebase store (local throwaway PostgreSQL)."""
from datetime import datetime, timezone
import json
from uuid import uuid4

from domain import Proposal
from import_store import import_prepared
from publication import alias_rows, export_event
from store import ReviewStore
from test_integration import decision, mapping, prepare

ACTOR = 'steward@example.com'
CREATED = {'one': datetime(2026, 1, 1, tzinfo=timezone.utc), 'b': datetime(2026, 2, 1, tzinfo=timezone.utc)}


def setup(pool):
    prepared = prepare(mappings=[mapping('a', 'one', 'p', True), mapping('b', provisional='p'),
                                 mapping('c', 'one', 'p'), mapping('d')],
                       pairs=[decision('a', 'b')])
    import_prepared(pool, prepared, release_manifest={'source_run_id': 'run'})
    with pool.connection() as conn:
        for key, customer in (('a', 'one'), ('b', 'b'), ('c', 'one'), ('d', 'd')):
            case_id = prepared.cases[0].case_id if key != 'd' else None
            record = {'record_key': key, 'source_system': 'Bookings', 'source_record_id': key,
                      'name': 'Guest ' + key, 'source_updated_at': None}
            conn.execute('INSERT INTO larkhaven_steward.release_guest_records VALUES (%s,%s,%s,%s,%s,%s,%s)',
                         ('run', key, customer, case_id, json.dumps(record), record['name'].lower(), None))
        for customer, created in CREATED.items():
            conn.execute('INSERT INTO larkhaven_steward.release_guest_ids VALUES (%s,%s,%s)', ('run', customer, created))
        conn.execute("INSERT INTO larkhaven_steward.release_identity_config VALUES ('run', %s, %s, '{}', now())",
                     (json.dumps({'full_name': 'priority'}), json.dumps({'Bookings': 10})))
    return ReviewStore(pool), prepared.cases[0].case_id


def decide(store, case_id, action, groups):
    case = store.get_case(case_id)
    proposal = Proposal(str(uuid4()), case.case_id, case.version, case.fingerprint, action,
                        tuple(tuple(g) for g in groups), 'Reason', (), 'human', ACTOR)
    store.propose(proposal)
    return store.apply(proposal.proposal_id, request_id=str(uuid4()), actor=ACTOR, mode='manual',
                       confirmed_digest=proposal.confirmation_digest)


def events(pool):
    with pool.connection() as conn:
        return [r[0] for r in conn.execute('SELECT payload FROM larkhaven_steward.outbox ORDER BY created_at').fetchall()]


def test_merge_keeps_the_oldest_resolver_id_and_unmerge_restores_both(steward_db):
    store, case_id = setup(steward_db)
    assert store.case_identities(store.get_case(case_id))['guest_ids'] == ['one', 'b']

    decide(store, case_id, 'MERGE', [['a', 'b', 'c']])
    merged = events(steward_db)[-1]
    assert merged['identities'] == [{'customer_id': 'one', 'records': ['a', 'b', 'c']}]
    assert merged['redirects'] == {'b': 'one'}
    assert {m['customer_id'] for m in export_event(merged)['memberships']} == {'one'}
    assert alias_rows(events(steward_db))[0]['retired_customer_id'] == 'b'

    view = store.guest('one')
    assert [r['record_key'] for r in view['records']] == ['a', 'b', 'c']
    assert view['undo']['label'] == 'Unmerge' and sorted(map(sorted, view['undo']['groups'])) == [['a', 'c'], ['b']]
    assert store.guest('b')['redirect'] == 'one'

    decide(store, case_id, view['undo']['action'], view['undo']['groups'])
    restored = events(steward_db)[-1]
    assert sorted((i['customer_id'], i['records']) for i in restored['identities']) == [('b', ['b']), ('one', ['a', 'c'])]
    assert restored['revived'] == ['b'] and restored['redirects'] == {}
    assert store.guest('b')['redirect'] is None
    assert [e['kind'] for e in store.guest('b')['history'] if e['kind'] != 'resolver'] == ['merged_into', 'restored']
    after = store.guest('one')
    assert [e['kind'] for e in after['history'] if e['kind'] != 'resolver'] == ['merged', 'unmerged']
    assert after['undo']['label'] == 'Re-merge'
    assert alias_rows(events(steward_db)) == []


def test_untouched_guest_outside_cases_has_a_golden_record(steward_db):
    store, _ = setup(steward_db)
    view = store.guest('d')
    assert [g['field'] for g in view['golden']] == ['name'] and view['undo'] is None
    assert store.guest_search('guest d')[0]['customer_id'] == 'd'
