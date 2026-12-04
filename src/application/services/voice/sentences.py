"""Cut a streamed answer into sentences, so each one can be spoken as soon as it is written.

The speech service cuts its input into sentences again (and strips markdown
and citation markers); this only decides when enough text has arrived to send.
"""

import re

# A sentence ends at . ! ? ؟ or … followed by a space, or at a line break. The
# space matters: "3.5" and "e.g.," stay whole.
_END = re.compile(r"(?:[.!?؟…]+[\"')\]»]*\s+|\n+)")


class SentenceBuffer:
    """Feed deltas in, take finished sentences out; ``flush`` returns the rest."""

    def __init__(self, min_chars: int = 24) -> None:
        # A sentence shorter than this waits for the next one, so "Yes." or
        # "1." is not a clip of its own.
        self.min_chars = min_chars
        self._text = ""

    def feed(self, delta: str) -> list[str]:
        self._text += delta
        sentences = []
        start = 0
        for match in _END.finditer(self._text):
            piece = self._text[start : match.end()].strip()
            if len(piece) >= self.min_chars:
                sentences.append(piece)
                start = match.end()
        self._text = self._text[start:]
        return sentences

    def flush(self) -> str:
        rest, self._text = self._text.strip(), ""
        return rest


_ARABIC = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")
_LATIN = re.compile(r"[A-Za-z]")


def script_lang(text: str) -> str:
    """ "ar" or "en" for typed text, by which script most of its letters are in."""
    return "ar" if len(_ARABIC.findall(text)) >= len(_LATIN.findall(text)) and _ARABIC.search(text) else "en"
