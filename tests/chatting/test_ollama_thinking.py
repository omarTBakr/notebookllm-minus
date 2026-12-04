"""Ollama's `think` flag: false is sent, not left out.

A reasoning model such as gemma4:e4b thinks by default, so a client built with
thinking=False that sent nothing still reasoned through ~700 hidden tokens per
guard verdict (12.6 s instead of 1.4 s, measured 2026-12-04).
"""

from types import SimpleNamespace

import pytest

from application.providers.chatting.LLMChattingFactory import LLMChattingFactory
from application.providers.chatting.OllamaChatProvider import OllamaChatProvider


class _Client:
    """Records each chat call; raises *refuse* while `think` is in the request."""

    def __init__(self, refuse: Exception | None = None) -> None:
        self.calls: list[dict] = []
        self.refuse = refuse

    async def chat(self, **request):
        self.calls.append(request)
        if self.refuse is not None and "think" in request:
            raise self.refuse
        if request.get("stream"):
            return self._stream()
        return SimpleNamespace(
            message=SimpleNamespace(content="ok"), prompt_eval_count=1, eval_count=1, done_reason="stop"
        )

    async def _stream(self):
        yield SimpleNamespace(message=SimpleNamespace(content="ok", thinking=None), done=True)


def _provider(thinking, client: _Client) -> OllamaChatProvider:
    provider = OllamaChatProvider(model_id="gemma4:e4b", base_url="http://ollama:11434", thinking=thinking)
    provider.client = client
    return provider


async def test_a_plain_call_sends_think_false():
    client = _Client()
    await _provider(False, client).generate_text("is this safe?")
    assert client.calls[0]["think"] is False


async def test_a_streamed_answer_sends_think_false():
    client = _Client()
    provider = _provider(False, client)
    async for _ in provider.stream_text("hello"):
        pass
    assert client.calls[0]["think"] is False


async def test_a_model_that_refuses_the_flag_is_asked_again_without_it():
    client = _Client(refuse=RuntimeError('"gemma3:4b" does not support thinking'))
    provider = _provider(True, client)
    assert await provider.generate_text("hi") == "ok"
    assert "think" in client.calls[0] and "think" not in client.calls[1]
    # ...and not offered it again.
    await provider.generate_text("hi again")
    assert "think" not in client.calls[2]


async def test_a_dead_host_is_not_mistaken_for_a_refusal():
    client = _Client(refuse=ConnectionError("connection refused"))
    provider = _provider(False, client)
    with pytest.raises(Exception):
        await provider.generate_text("hi")
    assert len(client.calls) == 1
    assert getattr(provider, "_thinking_supported", True) is True


def test_a_callers_thinking_false_beats_the_env_default(settings):
    on = settings.model_copy(update={"GENERATION_THINKING": "true"})
    assert LLMChattingFactory(on).create(provider="ollama").thinking is True
    off = on.model_copy(update={"CHAT_THINKING_OVERRIDE": False})
    assert LLMChattingFactory(off).create(provider="ollama").thinking is False
