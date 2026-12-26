"""What the Anthropic provider sends, and what it makes of the reply."""

from types import SimpleNamespace

import pytest

from application.providers.chatting.AnthropicChatProvider import AnthropicChatProvider
from shared.exceptions import LLMProviderError


def _provider(blocks, stop_reason="end_turn"):
    sent = []

    async def create(**request):
        sent.append(request)
        return SimpleNamespace(content=blocks, stop_reason=stop_reason, usage=None)

    provider = AnthropicChatProvider(api_key="test", model_id="claude-haiku-5-5")
    provider.client = SimpleNamespace(messages=SimpleNamespace(create=create))
    return provider, sent


THINKING = SimpleNamespace(type="thinking", thinking="")
TEXT = SimpleNamespace(type="text", text="42")


async def test_no_temperature_is_sent_and_thinking_has_room_of_its_own():
    provider, sent = _provider([THINKING, TEXT])

    assert await provider.generate_text("q", max_tokens=300, temperature=0.1) == "42"
    assert "temperature" not in sent[0]
    assert sent[0]["max_tokens"] == 300 + AnthropicChatProvider._THINKING_ROOM


async def test_pictures_reach_the_request():
    provider, sent = _provider([TEXT])

    await provider.generate_text("q", images=[(b"png", "image/png")])

    assert [block["type"] for block in sent[0]["messages"][-1]["content"]] == ["image", "text"]


@pytest.mark.parametrize("stop_reason", ["max_tokens", "refusal"])
async def test_a_reply_without_text_is_an_error_that_says_why(stop_reason):
    provider, _ = _provider([THINKING], stop_reason)

    with pytest.raises(LLMProviderError, match=stop_reason):
        await provider.generate_text("q")
