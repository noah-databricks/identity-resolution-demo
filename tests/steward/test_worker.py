import asyncio
from dataclasses import asdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[2] / 'apps/steward'))
from domain import IdentityRecord, ReviewCase, InvalidDecision
from worker import process_one


class Store:
    def __init__(self):
        case = ReviewCase('c', 'r', 1, (IdentityRecord('a', 's', 'a'),), (('a',),))
        self.request = {'run_id': 'run', 'actor': 'reviewer', 'message': 'Review', 'case_snapshot': asdict(case)}
        self.events = []
        self.finished = None
        self.error = None

    def claim(self):
        result, self.request = self.request, None
        return result

    def event(self, run_id, kind, payload):
        self.events.append(kind)

    def finish(self, run_id, proposal):
        self.finished = proposal

    def fail(self, run_id, code):
        self.error = code


def test_worker_persists_tools_but_not_uncommitted_proposal_event():
    store = Store()
    async def review(case, *, actor, message, emit):
        assert actor == 'reviewer'
        await emit('tool_result', {'tool': 'context'})
        await emit('proposal', {'not_yet_saved': True})
        return 'test-proposal'
    assert asyncio.run(process_one(store, review_fn=review))
    assert store.finished == 'test-proposal'
    assert store.events == ['tool_result']
    assert not asyncio.run(process_one(store, review_fn=review))


def test_worker_stores_safe_failure_code():
    for error, code in [(TimeoutError(), 'TIMEOUT'), (InvalidDecision('private data'), 'INVALID_RESULT'),
                        (RuntimeError('provider secret'), 'REVIEW_FAILED')]:
        store = Store()
        async def review(*args, **kwargs):
            raise error
        assert asyncio.run(process_one(store, review_fn=review))
        assert store.error == code
        assert store.finished is None
