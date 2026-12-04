"""Name the answer's language in the request itself, right before the model answers.

The prompts already say "answer in the language of the user's latest message",
and that was not enough: after ten English turns, gemma3:4b answered an Arabic
question in English four times out of four, with either locale's prompt, with
or without web pages. Without the history it answered in Arabic. A line naming
the language, placed just before the closing "Response:", fixed it (0 of 4);
the same line in the system prompt did not. Measured 2026-12-04.

Only Arabic and English are named, the two languages the app has prompts for.
A Latin-script question with accented letters (French, Spanish, ...) gets no
line, so the general rule decides as before.
"""

import re

_ARABIC = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿ]")
_LATIN = re.compile(r"[A-Za-z]")
_ACCENTED = re.compile(r"[À-ɏ]")


def answer_language(text: str) -> str | None:
    """ "ar" or "en" when *text* is plainly one of them, else None."""
    arabic, latin = len(_ARABIC.findall(text or "")), len(_LATIN.findall(text or ""))
    if arabic and arabic >= latin:
        return "ar"
    if latin and not _ACCENTED.search(text):
        return "en"
    return None


def with_answer_language(parser, prompt: str, question: str) -> str:
    """*prompt* with the line naming *question*'s language, before its closing label.

    A prompt that ends in a label such as "Response:" gets the line just above
    it, where it was measured to work; any other prompt (a bare question) gets
    it appended after a blank line.
    """
    lang = answer_language(question)
    if lang is None:
        return prompt
    line = parser.get("rag", f"answer_in_{lang}")
    head, newline, last = prompt.rpartition("\n")
    if newline and last.strip().endswith(":") and len(last.strip()) <= 20:
        return f"{head}\n{line}\n{last}"
    return f"{prompt}\n\n{line}"
