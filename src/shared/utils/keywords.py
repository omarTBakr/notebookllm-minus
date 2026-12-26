"""Splitting text into the words keyword search compares.

One splitter for everything: the stored passages and the question, PostgreSQL
and Qdrant. Two splitters that disagree on one letter would lose matches
without an error, so the databases never tokenise anything themselves.

What it has to get right here:

- **Codes and numbers stay whole.** "SKU-4471" is kept as itself and as its
  parts, and "1,577" is the number 1577. These are what embeddings blur.
- **Arabic as people type it.** Vowel marks, tatweel and the letter forms
  writers mix (أ إ آ ا, ى ي, ة ه) are folded, and Arabic digits become 0-9.
- **Light stemming only**, enough for "returns" to meet "return" and
  "المراصد" to meet "مراصد". A wrong stem joins unrelated words.
"""

import re
import unicodedata

# A word, with the marks that join a code or a decimal: SKU-4471, 10.5, a/b.
_TOKEN = re.compile(r"[^\W_]+(?:[-._/:&'’][^\W_]+)*")
_PARTS = re.compile(r"[^\W_]+")
_THOUSANDS = re.compile(r"(?<=\d)[,٬](?=\d{3}(?!\d))")
_POSSESSIVE = re.compile(r"['’]s$")
_DECIMAL = re.compile(r"\d+\.\d+")

_ARABIC = re.compile(r"[\u0621-\u064a]")
_ARABIC_MARKS = re.compile(r"[\u0610-\u061a\u0640\u064b-\u065f\u0670\u06d6-\u06ed]")
_ARABIC_LETTERS = str.maketrans("أإآٱىة", "اااايه")

_ARABIC_PREFIXES = ("وال", "بال", "كال", "فال", "لل", "ال")
_ARABIC_SUFFIXES = ("ها", "ان", "ات", "ون", "ين", "يه", "ه", "ي")
_ENGLISH_SUFFIXES = (("ies", "y"), ("sses", "ss"), ("ing", ""), ("ed", ""), ("es", ""), ("s", ""))

# Only words that carry no meaning in any question. Kept short: BM25 already
# gives a word found everywhere almost no weight.
_STOPWORDS = frozenset(
    "a an and are as at be been but by can could did do does for from had has have how i if in into is it its"
    " me my of on or our shall should so such than that the their them then there these they this those to was"
    " we were what when where which who whom whose why will with would you your".split()
) | frozenset(
    "من الي عن علي في مع هذا هذه ذلك تلك التي الذي الذين هو هي هم ما ماذا متي اين كيف لماذا كم هل او ثم ان انه"
    " انها كان كانت قد لا لم لن كل بعد قبل بين اي و".split()
)


def _stem_english(word: str) -> str:
    for suffix, replacement in _ENGLISH_SUFFIXES:
        # "ss" is part of the word ("loss"), not a plural.
        if word.endswith(suffix) and not (suffix == "s" and word.endswith(("ss", "us", "is"))):
            stem = word[: -len(suffix)] + replacement
            if len(stem) < 3:
                return word
            # "stopped" -> "stop", so it meets "stop"
            if suffix in ("ing", "ed") and len(stem) > 3 and stem[-1] == stem[-2] and stem[-1] not in "lsz":
                stem = stem[:-1]
            # "saved", "saves", "saving" and "save" all end up as "sav"
            return stem.rstrip("e") if len(stem) > 3 else stem
    return word.rstrip("e") if len(word) > 3 else word


def _stem_arabic(word: str) -> str:
    for prefix in _ARABIC_PREFIXES:
        if word.startswith(prefix) and len(word) - len(prefix) >= 3:
            word = word[len(prefix) :]
            break
    for suffix in _ARABIC_SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def _stem(word: str) -> str:
    if _ARABIC.search(word):
        return _stem_arabic(word)
    if word.isascii() and word.isalpha():
        return _stem_english(word)
    return word


def _normalise(text: str) -> str:
    text = _ARABIC_MARKS.sub("", unicodedata.normalize("NFKC", text)).translate(_ARABIC_LETTERS)
    text = "".join(str(unicodedata.digit(c)) if c.isdigit() and not c.isascii() else c for c in text)
    return _THOUSANDS.sub("", text.replace("٫", ".")).casefold()


def keywords(text: str | None) -> list[str]:
    """The words of *text* in order, repeated as often as they appear."""
    found = []

    for match in _TOKEN.finditer(_normalise(text or "")):
        token = _POSSESSIVE.sub("", match.group())
        parts = _PARTS.findall(token)

        if _DECIMAL.fullmatch(token):
            # 1577.00 is 1577, and 3.10 is 3.1
            found.append(token.rstrip("0").rstrip("."))
            continue
        if len(parts) > 1:
            found.append(token)

        for part in parts:
            # One letter says nothing alone, but one digit is an answer.
            if part in _STOPWORDS or (len(part) == 1 and not part.isdigit()):
                continue
            found.append(_stem(part))

    return found
