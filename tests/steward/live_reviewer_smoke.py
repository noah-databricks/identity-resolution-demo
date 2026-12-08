"""Explicit live check; never collected by pytest or imported by the app.

Requires REVIEW_MODEL, MLFLOW_EXPERIMENT_ID and authenticated Databricks profile.
This tests the agent protocol, not the resolver's seven release scenarios.
"""
import asyncio
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parents[2] / 'apps/steward'))
import mlflow
from domain import IdentityRecord, ReviewCase
from reviewer import configure_tracing, review


async def main():
    configure_tracing(os.environ['MLFLOW_EXPERIMENT_ID'])
    case = ReviewCase('protocol-smoke-shared-office', 'protocol-smoke', 1, (
        IdentityRecord('office-a', 'Bookings', 'office-a', name='Alice Brown',
                       email='events@example.test', phone='+61255550100',
                       date_of_birth='1980-04-19', contact_context='corporate shared inbox and office phone'),
        IdentityRecord('office-b', 'Bookings', 'office-b', name='David Smith',
                       email='events@example.test', phone='+61255550100',
                       date_of_birth='1992-08-27', contact_context='corporate shared inbox and office phone'),
    ), (('office-a',), ('office-b',)), (('office-a', 'office-b'),))
    events = []

    async def emit(kind, payload):
        # Print event names only; full source/tool payload stays out of console.
        events.append((kind, payload))
        print(json.dumps({'event': kind, 'tool': payload.get('tool')}), flush=True)

    proposal = await review(case, actor='live-protocol-validation',
                            message='Review these records and recommend an identity grouping.', emit=emit)
    assert proposal.action == 'SEPARATE', proposal.action
    assert proposal.trace_id
    tools = {payload.get('tool') for kind, payload in events if kind == 'tool_result'}
    assert {'get_case_context', 'get_pipeline_observations', 'preview_resolution'} <= tools
    for tool in tools:
        started = next(i for i, (kind, payload) in enumerate(events)
                       if kind == 'tool_started' and payload.get('tool') == tool)
        completed = next(i for i, (kind, payload) in enumerate(events)
                         if kind == 'tool_result' and payload.get('tool') == tool)
        assert started < completed, 'Each tool must visibly start before its result'
    mlflow.flush_trace_async_logging()
    trace = mlflow.get_trace(proposal.trace_id)
    assert trace is not None
    assert len(trace.data.spans) > 1, 'Expected model-call spans as well as root'
    print(json.dumps({'action': proposal.action, 'trace_id': proposal.trace_id,
                      'span_count': len(trace.data.spans), 'writes_performed': 0}), flush=True)


if __name__ == '__main__':
    asyncio.run(main())
