"""Client ownership tests; no model invocation or remote credentials required."""
import asyncio
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parents[2] / 'apps/steward'))
import reviewer


@pytest.mark.parametrize('failure', [None, RuntimeError, asyncio.CancelledError])
def test_owned_gateway_client_closes_on_every_exit(monkeypatch, failure):
    class Client:
        closed = 0

        def __init__(self, **kwargs):
            assert kwargs['use_ai_gateway'] is True

        async def close(self):
            self.closed += 1

    client = Client(use_ai_gateway=True)
    monkeypatch.setattr(reviewer, 'AsyncDatabricksOpenAI', lambda **kw: client)
    monkeypatch.setattr(reviewer, 'OpenAIChatCompletionsModel', lambda **kw: kw)
    monkeypatch.setenv('REVIEW_MODEL', 'system.ai.test-model')

    async def run():
        async with reviewer.review_model() as model:
            assert model['openai_client'] is client
            if failure:
                raise failure()

    if failure:
        with pytest.raises(failure):
            asyncio.run(run())
    else:
        asyncio.run(run())
    assert client.closed == 1


def test_injected_model_is_borrowed_not_closed():
    model = object()

    async def run():
        async with reviewer.review_model(model) as active:
            assert active is model

    asyncio.run(run())
