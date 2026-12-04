"""VoiceSession: utterances become turns, answers are spoken a sentence at a time, talking interrupts."""

import asyncio

from application.services.voice import VoiceSession

from .fakes import FakeSpeech, scripted_answer

S1 = "The study covered twelve hospitals. "
S2 = "Most of them were in Cairo. "
S3 = "That is all it says."


class Browser:
    """What the session sent, frames and audio in order."""

    def __init__(self) -> None:
        self.frames: list = []

    async def __call__(self, frame) -> None:
        self.frames.append(frame)

    def types(self) -> list:
        return ["<pcm>" if isinstance(f, bytes) else f["type"] for f in self.frames]

    def of(self, kind: str) -> list[dict]:
        return [f for f in self.frames if isinstance(f, dict) and f["type"] == kind]


async def until(predicate, timeout: float = 2.0) -> None:
    async def loop():
        while not predicate():
            await asyncio.sleep(0.005)

    await asyncio.wait_for(loop(), timeout)


async def test_a_final_utterance_is_answered_and_spoken_sentence_by_sentence():
    speech, browser, stored = FakeSpeech(), Browser(), []
    session = VoiceSession(speech, browser, scripted_answer(S1, S2, S3, stored=stored))
    listening = asyncio.create_task(session.listen(speech.transcript))

    await speech.transcript.push({"type": "speech_start"}, {"type": "partial", "text": "how many", "lang": "en"})
    await speech.transcript.push({"type": "final", "text": "How many hospitals?", "lang": "en", "prob": 0.99})
    await until(lambda: browser.of("turn_end"))

    assert stored == [("How many hospitals?", "en", S1 + S2 + S3)]
    assert [s[0] for s in speech.spoken] == [S1.strip(), S2.strip(), S3]
    assert all(lang == "en" for _, _, lang in speech.spoken)
    kinds = browser.types()
    assert kinds[:3] == ["speech_start", "partial", "user"]
    assert kinds.index("done") < kinds.index("turn_end")
    # Each sentence: an audio header, then PCM cut on sample boundaries.
    assert [f["text"] for f in browser.of("audio")] == [S1.strip(), S2.strip(), S3]
    pcm = [f for f in browser.frames if isinstance(f, bytes)]
    assert all(len(chunk) % 2 == 0 for chunk in pcm)
    assert b"".join(pcm[:2]) == b"\x01\x02\x03\x04\x05\x06"
    await speech.transcript.end()
    await listening


async def test_the_detected_language_picks_the_answer_language_and_the_voice():
    speech, browser, stored = FakeSpeech(), Browser(), []
    session = VoiceSession(
        speech, browser, scripted_answer("هذه إجابة عربية قصيرة جدا.", stored=stored), voices={"ar": "piper-ar-dii"}
    )
    await session.ask("ما هذا؟", "ar")
    await session.wait()
    assert stored[0][1] == "ar"
    assert speech.spoken == [("هذه إجابة عربية قصيرة جدا.", "piper-ar-dii", "ar")]


async def test_a_pinned_language_is_used_when_the_utterance_has_none():
    speech, browser, stored = FakeSpeech(), Browser(), []
    session = VoiceSession(speech, browser, scripted_answer(S3, stored=stored), lang="ar")
    await session.ask("typed question")
    await session.wait()
    assert stored[0][1] == "ar"


async def test_talking_over_the_answer_interrupts_it_and_keeps_what_was_said():
    hold = asyncio.Event()
    speech, browser, stored = FakeSpeech(), Browser(), []
    session = VoiceSession(speech, browser, scripted_answer(S1, "|", S2, stored=stored, hold=hold))
    listening = asyncio.create_task(session.listen(speech.transcript))

    await speech.transcript.push({"type": "final", "text": "Tell me about it", "lang": "en"})
    await until(lambda: speech.spoken)
    await speech.transcript.push({"type": "speech_start"})
    await until(lambda: browser.of("interrupted"))

    assert stored == [("Tell me about it", "en", S1)]
    assert not session.busy
    assert not browser.of("turn_end")
    kinds = browser.types()
    assert kinds.index("speech_start") < kinds.index("interrupted")
    await speech.transcript.end()
    await listening


async def test_speech_start_with_nothing_playing_interrupts_nothing():
    speech, browser = FakeSpeech(), Browser()
    session = VoiceSession(speech, browser, scripted_answer(S3))
    listening = asyncio.create_task(session.listen(speech.transcript))
    await speech.transcript.push({"type": "speech_start"}, {"type": "discarded"})
    await speech.transcript.end()
    await listening
    assert browser.types() == ["speech_start", "discarded"]


async def test_a_new_utterance_replaces_the_turn_in_progress():
    hold = asyncio.Event()
    speech, browser, stored = FakeSpeech(), Browser(), []
    session = VoiceSession(speech, browser, scripted_answer(S1, "|", S2, stored=stored, hold=hold))
    await session.ask("first", "en")
    await until(lambda: browser.of("delta"))
    hold.set()
    await session.ask("second", "en")
    await session.wait()
    assert [q for q, _, _ in stored][-1] == "second"


async def test_only_released_text_is_spoken_and_a_refusal_is_said_instead():
    async def guarded(question, lang):
        yield {"type": "delta", "text": S1}
        yield {"type": "guardrail", "stage": "output", "message": "I can't continue with that."}
        yield {"type": "done"}

    speech, browser = FakeSpeech(), Browser()
    session = VoiceSession(speech, browser, guarded)
    await session.ask("q", "en")
    await session.wait()
    assert [s[0] for s in speech.spoken] == [S1.strip(), "I can't continue with that."]
    assert browser.of("guardrail")


async def test_muted_turns_are_written_but_not_spoken():
    speech, browser = FakeSpeech(), Browser()
    session = VoiceSession(speech, browser, scripted_answer(S1, S2))
    session.configure({"muted": True})
    await session.ask("q", "en")
    await session.wait()
    assert speech.spoken == []
    assert len(browser.of("delta")) == 2
    assert browser.of("turn_end")


async def test_a_speech_failure_keeps_the_text_and_says_so_once():
    speech, browser = FakeSpeech(fail=True), Browser()
    session = VoiceSession(speech, browser, scripted_answer(S1, S2, S3))
    await session.ask("q", "en")
    await session.wait()
    assert len(browser.of("speech_error")) == 1
    assert len(browser.of("delta")) == 3
    assert browser.of("turn_end")


async def test_a_failing_answer_reports_an_error_and_the_session_goes_on():
    async def broken(question, lang):
        raise RuntimeError("model down")
        yield  # pragma: no cover

    speech, browser = FakeSpeech(), Browser()
    session = VoiceSession(speech, browser, broken)
    await session.ask("q", "en")
    await session.wait()
    assert browser.of("error")
    session.answer = scripted_answer(S3)
    await session.ask("again", "en")
    await session.wait()
    assert browser.of("turn_end")


async def test_configure_keeps_only_known_languages_and_clamps_speed():
    session = VoiceSession(FakeSpeech(), Browser(), scripted_answer())
    session.configure({"lang": "fr", "voices": {"ar": "piper-ar-miro", "fr": "x", "en": ""}, "speed": 9})
    assert session.lang is None
    assert session.voices == {"ar": "piper-ar-miro"}
    assert session.speed == 2.0
    session.configure({"lang": "en", "speed": "fast"})
    assert session.lang == "en"
    assert session.speed == 2.0


async def test_each_sentence_is_spoken_in_the_voice_of_its_own_script():
    """An English sentence in an Arabic answer goes to the English voice (tiny-voca cannot say Latin)."""
    speech, browser = FakeSpeech(), Browser()
    answer = scripted_answer("هذه الجملة الأولى بالعربية. ", "Based on the notebook, this one is English. ")
    session = VoiceSession(speech, browser, answer, voices={"ar": "tinyvoca-ar-assistant-f", "en": "piper-en-lessac"})
    await session.ask("ما هذا؟", "ar")
    await session.wait()
    assert speech.spoken == [
        ("هذه الجملة الأولى بالعربية.", "tinyvoca-ar-assistant-f", "ar"),
        ("Based on the notebook, this one is English.", "piper-en-lessac", "en"),
    ]
