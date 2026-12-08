"""Exercise real PostgreSQL operations inside an outer rollback-only transaction.

No test case or publication event survives. This verifies SQL/constraints and
retry behavior, not committed durability, concurrency or app-principal access.
"""
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).parents[2] / 'apps/steward'))
from psycopg import Rollback
from psycopg.types.json import Jsonb
from domain import IdentityRecord, ReviewCase, Proposal, InvalidDecision, StaleDecision
from lakebase import create_pool
from store import ReviewStore
from agent_store import AgentStore


def main():
    case_id = 'storage-smoke-' + str(uuid4())
    with create_pool() as pool:
        with pool.connection() as conn:
            with conn.transaction():
                assert conn.execute("SELECT count(*) FROM larkhaven_steward.agent_runs WHERE status='QUEUED'").fetchone()[0] == 0, 'Run only with an empty agent queue'
                class TransactionPool:
                    @contextmanager
                    def connection(self):
                        yield conn

                store = ReviewStore(TransactionPool())
                case = ReviewCase(case_id, 'storage-smoke', 1,
                    (IdentityRecord('a', 'test', 'a'), IdentityRecord('b', 'test', 'b')),
                    (('a',), ('b',)), (('a', 'b'),))
                conn.execute('INSERT INTO larkhaven_steward.review_cases '
                    '(case_id,source_run_id,version,payload,search_text) VALUES (%s,%s,%s,%s,%s)',
                    (case_id, case.source_run_id, 1, Jsonb(asdict(case)), ''))
                agents = AgentStore(TransactionPool())
                enqueue_args = dict(case_id=case_id, case_version=1, actor='storage-smoke',
                                    mode='confirm', message='Review this case', request_id=str(uuid4()))
                queued = agents.enqueue(**enqueue_args)
                replay = agents.enqueue(**enqueue_args)
                assert replay['replayed'] and replay['run_id'] == queued['run_id']
                claimed = agents.claim()
                assert claimed['run_id'] == queued['run_id']
                assert claimed['case_snapshot'] == asdict(case) or load_snapshot_matches(claimed, case)
                assert agents.claim() is None
                proposal = Proposal(str(uuid4()), case_id, 1, case.fingerprint,
                    'SEPARATE', case.current_groups, 'Cannot-link constraint',
                    ('cannot_link',), 'human', 'storage-smoke')
                # Test trace marker only: this is transaction testing, not live
                # inference. The outer rollback prevents any event publication.
                agent_proposal = replace(proposal, proposal_id=str(uuid4()), origin='agent',
                                         trace_id='test-transaction-only')
                completed = agents.finish(queued['run_id'], agent_proposal)
                assert completed['applied'] is None
                assert store.get_case(case_id).version == 1
                assert conn.execute('SELECT count(*) FROM larkhaven_steward.decisions WHERE case_id=%s',
                                    (case_id,)).fetchone()[0] == 0
                try:
                    agents.finish(queued['run_id'], agent_proposal)
                except InvalidDecision:
                    pass
                else:
                    raise AssertionError('Completed run finished twice')
                store.propose(proposal)
                request_id = str(uuid4())
                result = store.confirm(proposal.proposal_id, request_id=request_id,
                    actor='storage-smoke', confirmed_digest=proposal.confirmation_digest)
                assert result['case_version'] == 2
                assert store.get_case(case_id).version == 2
                retry = store.confirm(proposal.proposal_id, request_id=request_id,
                    actor='storage-smoke', confirmed_digest=proposal.confirmation_digest)
                assert retry['replayed'] and retry['decision_id'] == result['decision_id']
                try:
                    store.confirm(proposal.proposal_id, request_id=request_id,
                        actor='storage-smoke', confirmed_digest='0'*64)
                except InvalidDecision:
                    pass
                else:
                    raise AssertionError('Invalid retry confirmation was accepted')
                try:
                    store.confirm(proposal.proposal_id, request_id=str(uuid4()),
                        actor='storage-smoke', confirmed_digest=proposal.confirmation_digest)
                except StaleDecision:
                    pass
                else:
                    raise AssertionError('Stale proposal was accepted')
                assert conn.execute('SELECT count(*) FROM larkhaven_steward.decisions WHERE case_id=%s',
                                    (case_id,)).fetchone()[0] == 1
                assert conn.execute('SELECT count(*) FROM larkhaven_steward.outbox WHERE event_id=%s',
                                    (result['decision_id'],)).fetchone()[0] == 1
                auto_case = replace(case, case_id=case_id + '-auto')
                conn.execute('INSERT INTO larkhaven_steward.review_cases '
                    '(case_id,source_run_id,version,payload,search_text) VALUES (%s,%s,%s,%s,%s)',
                    (auto_case.case_id, auto_case.source_run_id, 1, Jsonb(asdict(auto_case)), ''))
                auto_run = agents.enqueue(**{**enqueue_args, 'case_id': auto_case.case_id,
                                             'mode': 'auto', 'request_id': str(uuid4())})
                assert agents.claim()['run_id'] == auto_run['run_id']
                auto_proposal = replace(agent_proposal, proposal_id=str(uuid4()),
                    case_id=auto_case.case_id, evidence_fingerprint=auto_case.fingerprint,
                    action='MERGE', groups=(('a','b'),),
                    rationale='Strong personal evidence supports one guest despite pipeline conflict')
                auto_result = agents.finish(auto_run['run_id'], auto_proposal)
                assert auto_result['applied']['case_version'] == 2
                assert store.get_case(auto_case.case_id).version == 2
                assert store.get_case(auto_case.case_id).current_groups == (('a','b'),)
                assert conn.execute('SELECT status,proposal_id FROM larkhaven_steward.agent_runs WHERE run_id=%s',
                    (auto_run['run_id'],)).fetchone() == ('COMPLETED', auto_proposal.proposal_id)
                assert conn.execute('SELECT mode FROM larkhaven_steward.decisions WHERE case_id=%s',
                                    (auto_case.case_id,)).fetchone()[0] == 'auto'
                raise Rollback()
        with pool.connection() as conn:
            assert conn.execute('SELECT count(*) FROM larkhaven_steward.review_cases WHERE case_id=%s',
                                (case_id,)).fetchone()[0] == 0
    print('PASS: queue, confirm/auto completion, apply, retries, stale rejection, decision/outbox atomicity; fixture rolled back')


def load_snapshot_matches(claimed, case):
    from store import load_case
    return load_case(claimed['case_snapshot']) == case


if __name__ == '__main__':
    main()
