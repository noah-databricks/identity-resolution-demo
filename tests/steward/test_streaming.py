import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parents[2] / 'apps/steward'))
import review_stream
from presentation import public_event
from api import create_app


def test_partial_public_message_only():
    assert review_stream.public_text('{"message":"Hello') == 'Hello'
    assert review_stream.public_text('{"preview_id":"secret') == ''
    assert review_stream.public_text('{"message":3}') == ''
    assert review_stream.public_text('{') == ''
    assert review_stream.public_text('{"message":"张雨桐\\nHello') == '张雨桐\nHello'


def test_stream_is_masked_server_side():
    assert public_event('text_snapshot', {'text':'Private Guest'}, masked=True) == {'content_masked':True}


def test_real_delta_forwarding_and_final_flush(monkeypatch):
    class Result:
        async def stream_events(self):
            yield NS(type='raw_response_event',data=NS(type='response.reasoning_text.delta',delta='private reasoning'))
            for delta in ['{"message":"Hello', ' world","preview_id":"p1"}']:
                yield NS(type='raw_response_event',data=NS(type='response.output_text.delta',delta=delta))
        def cancel(self):
            raise AssertionError('Successful stream must not cancel')
    monkeypatch.setattr(review_stream.Runner,'run_streamed',lambda *a,**kw: Result())
    events=[]
    async def emit(kind,payload): events.append((kind,payload))
    asyncio.run(review_stream.run_streamed_review(None,'message',emit=emit,timeout=1))
    assert events[0][1]['text']=='Hello'
    assert events[-1][1]['text']=='Hello world'
    assert 'private reasoning' not in str(events)


def test_timeout_cancels_underlying_run(monkeypatch):
    class Result:
        cancelled=False
        async def stream_events(self):
            await asyncio.sleep(1)
            yield None
        def cancel(self): self.cancelled=True
    result=Result()
    monkeypatch.setattr(review_stream.Runner,'run_streamed',lambda *a,**kw:result)
    async def emit(*args): pass
    with pytest.raises(TimeoutError):
        asyncio.run(review_stream.run_streamed_review(None,'message',emit=emit,timeout=.01))
    assert result.cancelled


def test_sse_authorization_masking_and_completion():
    class Agents:
        def read_run(self,run_id,*,actor,after,masked):
            if actor!='reviewer@example.test': raise KeyError(run_id)
            return {'status':'COMPLETED','next_cursor':1,'events':[{'sequence':1,
                'type':'text_snapshot','payload':public_event('text_snapshot',{'text':'Private Guest'},masked=masked)}]}
    with TestClient(create_app(object(),Agents())) as client:
        assert client.get('/api/agent-runs/run/stream').status_code==401
        assert client.get('/api/agent-runs/run/stream',headers={'x-forwarded-email':'other'}).status_code==404
        result=client.get('/api/agent-runs/run/stream',headers={'x-forwarded-email':'reviewer@example.test'})
        assert result.status_code==200
        assert result.headers['content-type'].startswith('text/event-stream')
        assert 'event: update' in result.text
        assert 'Private Guest' not in result.text
        assert 'content_masked' in result.text
