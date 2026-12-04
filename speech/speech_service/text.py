"""Cut a reply into sentences, so the first one can be spoken while the rest are made.

Handles Arabic punctuation (؟ ؛ ،), keeps decimals ("3.5") and common English
abbreviations ("e.g.", "Dr.") inside their sentence, and cuts a very long
sentence at a comma so the first audio never waits on a whole paragraph.
Markdown that reads badly aloud (bullets, emphasis, citation markers) is dropped.
"""

import re

_ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "st", "vs", "etc", "e.g", "i.e", "fig", "no", "approx", "inc", "ltd", "u.s",
}  # fmt: skip

# A sentence ends at . ! ? ؟ … or a newline, then whitespace (or the end).
_END = re.compile(r"([.!?؟…]+[\"'”’)\]]*)(\s+|$)|\n+")
_CITATION = re.compile(r"\s*\[\d+(?:\s*[,،]\s*\d+)*\]")
_MARKDOWN = re.compile(r"(\*\*|__|`|^#+\s*|^\s*[-*•]\s+|^\s*\d+[.)]\s+)", re.MULTILINE)
_CLAUSE = re.compile(r"(?<=[,،;؛:])\s+")


def clean_for_speech(text: str) -> str:
    text = _CITATION.sub("", text)
    text = _MARKDOWN.sub("", text)
    return text


def _ends_on_abbreviation(chunk: str) -> bool:
    word = chunk.rstrip(".").rsplit(None, 1)[-1].lower() if chunk.strip() else ""
    return word in _ABBREVIATIONS or (len(word) == 1 and word.isalpha() and word.isascii())


def split_sentences(text: str, max_chars: int = 220) -> list[str]:
    text = clean_for_speech(text)
    sentences: list[str] = []
    buffer = ""
    position = 0
    for match in _END.finditer(text):
        piece = text[position : match.end()]
        position = match.end()
        candidate = buffer + piece
        punct = match.group(1) or ""
        # "3.5" never matches (no space after the dot); "Dr. Smith" would.
        if punct.startswith(".") and len(punct) == 1 and _ends_on_abbreviation(candidate.rstrip()):
            buffer = candidate
            continue
        sentences.append(candidate)
        buffer = ""
    tail = buffer + text[position:]
    if tail.strip():
        sentences.append(tail)

    out: list[str] = []
    for sentence in (s.strip() for s in sentences):
        if not sentence:
            continue
        out.extend(_cut_long(sentence, max_chars))
    return out


def _cut_long(sentence: str, max_chars: int) -> list[str]:
    if len(sentence) <= max_chars:
        return [sentence]
    parts: list[str] = []
    current = ""
    for clause in _CLAUSE.split(sentence):
        if current and len(current) + 1 + len(clause) > max_chars:
            parts.append(current)
            current = clause
        else:
            current = f"{current} {clause}" if current else clause
    if current:
        parts.append(current)
    return parts
