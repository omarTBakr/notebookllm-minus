"""Stand-ins for Whisper, the VAD and the voices, so the logic is tested without models."""

import threading

import numpy as np

from speech_service.stt import Transcript


class FakeTranscriber:
    device = "cpu"

    def __init__(self, text="hello there", lang="en", gate: threading.Event | None = None):
        self.text, self.lang, self.gate = text, lang, gate
        self.calls: list[tuple[int, str | None]] = []

    def transcribe(self, audio, lang):
        if self.gate is not None:
            self.gate.wait(5)
        self.calls.append((len(audio), lang))
        return Transcript(self.text, lang or self.lang, 0.99, 0.01, self.device)


class ScriptedVad:
    """Speech is any sample above 0.1; silence after speech closes the segment."""

    def __init__(self):
        self.open: list[np.ndarray] = []
        self.done: list[tuple[int, np.ndarray]] = []
        self.speaking = False
        self.seen = 0  # samples accepted so far
        self.start = 0

    def accept(self, samples):
        loud = bool(np.abs(samples).max(initial=0) > 0.1)
        if loud:
            if not self.speaking:
                self.start = self.seen
            self.speaking = True
            self.open.append(samples)
        elif self.speaking:
            self.done.append((self.start, np.concatenate(self.open)))
            self.open, self.speaking = [], False
        self.seen += len(samples)

    def speech_detected(self):
        return self.speaking

    def pop_segments(self):
        out, self.done = self.done, []
        return out

    def current(self):
        return self.start, (np.concatenate(self.open) if self.open else np.zeros(0, np.float32))

    def flush(self):
        if self.open:
            self.done.append((self.start, np.concatenate(self.open)))
            self.open, self.speaking = [], False


def pcm(seconds, loud):
    value = 8000 if loud else 0
    return (np.full(int(16000 * seconds), value, dtype="<i2")).tobytes()
