"""A microphone stream becomes speech_start, partial and final events, in order."""

import asyncio
import threading

from speech_service.stt import StreamSession
from tests.fakes import FakeTranscriber, ScriptedVad, pcm


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


async def run(session_kwargs, steps):
    events = []

    async def emit(event):
        events.append(event)

    session = StreamSession(emit=emit, **session_kwargs)
    for step in steps:
        await step(session)
    await session.finish()
    return events


async def test_one_utterance_gives_speech_start_then_a_final():
    transcriber = FakeTranscriber("what is the range")
    events = await run(
        dict(transcriber=transcriber, vad=ScriptedVad(), partial_interval_s=99),
        [lambda s: s.feed(pcm(1.0, True)), lambda s: s.feed(pcm(0.5, False))],
    )
    assert [e["type"] for e in events] == ["speech_start", "final"]
    final = events[-1]
    assert final["text"] == "what is the range" and final["lang"] == "en"
    assert final["duration_s"] == 1.0
    assert transcriber.calls[-1][0] == 16000  # nothing came before it to add


async def test_the_audio_just_before_speech_is_sent_with_it():
    transcriber = FakeTranscriber()
    await run(
        dict(transcriber=transcriber, vad=ScriptedVad(), partial_interval_s=99),
        [lambda s: s.feed(pcm(1.0, False)), lambda s: s.feed(pcm(1.0, True)), lambda s: s.feed(pcm(0.5, False))],
    )
    assert transcriber.calls[-1][0] == 16000 + int(StreamSession.PREROLL_S * 16000)


async def test_a_long_utterance_keeps_the_audio_from_before_it_began():
    transcriber = FakeTranscriber()
    await run(
        dict(transcriber=transcriber, vad=ScriptedVad(), partial_interval_s=99),
        [lambda s: s.feed(pcm(1.0, False))]
        + [lambda s: s.feed(pcm(1.0, True)) for _ in range(6)]
        + [lambda s: s.feed(pcm(0.5, False))],
    )
    assert transcriber.calls[-1][0] == 6 * 16000 + int(StreamSession.PREROLL_S * 16000)


async def test_partials_come_while_speaking_and_stop_after():
    clock = Clock()
    transcriber = FakeTranscriber("so far")
    transcriber.device = "cuda"

    async def speak_a_while(session):
        for _ in range(4):
            await session.feed(pcm(0.5, True))
            clock.now += 1.0
            await asyncio.sleep(0.05)  # let a partial finish

    events = await run(
        dict(transcriber=transcriber, vad=ScriptedVad(), partial_interval_s=0.8, clock=clock),
        [speak_a_while, lambda s: s.feed(pcm(0.5, False))],
    )
    types = [e["type"] for e in events]
    assert types[0] == "speech_start" and types[-1] == "final"
    assert types.count("partial") >= 2
    assert "partial" not in types[types.index("final") :]


async def test_a_pinned_language_is_passed_to_whisper():
    transcriber = FakeTranscriber()
    events = await run(
        dict(transcriber=transcriber, vad=ScriptedVad(), lang="ar", partial_interval_s=99),
        [lambda s: s.feed(pcm(1.0, True)), lambda s: s.feed(pcm(0.2, False))],
    )
    assert transcriber.calls[-1][1] == "ar"
    assert events[-1]["lang"] == "ar"


async def test_an_unknown_language_pin_means_auto():
    transcriber = FakeTranscriber()
    await run(
        dict(transcriber=transcriber, vad=ScriptedVad(), lang="fr", partial_interval_s=99),
        [lambda s: s.feed(pcm(1.0, True)), lambda s: s.feed(pcm(0.2, False))],
    )
    assert transcriber.calls[-1][1] is None


async def test_speech_still_open_at_the_end_is_transcribed():
    events = await run(
        dict(transcriber=FakeTranscriber("cut off"), vad=ScriptedVad(), partial_interval_s=99),
        [lambda s: s.feed(pcm(1.0, True))],
    )
    assert events[-1]["type"] == "final" and events[-1]["text"] == "cut off"


async def test_feeding_never_waits_on_a_slow_transcription():
    gate = threading.Event()
    transcriber = FakeTranscriber("slow", gate=gate)
    events = []

    async def emit(event):
        events.append(event)

    session = StreamSession(transcriber, ScriptedVad(), emit, partial_interval_s=99)
    await session.feed(pcm(1.0, True))
    await session.feed(pcm(0.2, False))  # first utterance queued; Whisper is stuck
    await asyncio.wait_for(session.feed(pcm(1.0, True)), 0.5)  # the next one still starts
    assert [e["type"] for e in events] == ["speech_start", "speech_start"]
    gate.set()
    await session.finish()
    assert [e["type"] for e in events].count("final") == 2


async def test_silence_that_whisper_finds_empty_is_discarded():
    events = await run(
        dict(transcriber=FakeTranscriber(""), vad=ScriptedVad(), partial_interval_s=99),
        [lambda s: s.feed(pcm(1.0, True)), lambda s: s.feed(pcm(0.2, False))],
    )
    assert events[-1] == {"type": "discarded"}


async def test_on_the_cpu_there_are_no_partials_unless_asked_for():
    for cpu_partials, expected in ((False, 0), (True, 1)):
        clock = Clock()

        async def speak(session):
            await session.feed(pcm(0.5, True))
            clock.now += 1.0
            await session.feed(pcm(0.5, True))
            await asyncio.sleep(0.05)

        events = await run(
            dict(
                transcriber=FakeTranscriber(),
                vad=ScriptedVad(),
                partial_interval_s=0.8,
                cpu_partials=cpu_partials,
                clock=clock,
            ),
            [speak, lambda s: s.feed(pcm(0.5, False))],
        )
        assert [e["type"] for e in events].count("partial") == expected
