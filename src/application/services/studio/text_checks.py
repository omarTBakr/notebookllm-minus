"""What code can check in generated text without asking a model.

Shared by the Studio kinds that check their own output: the slide deck's
critic loop and the infographic's repair round. Each check is a plain function
of strings, so a test can state exactly what counts as a new number, a name or
a sentence in the wrong language.

- Numbers are compared by *value*, in any spelling: "549,000", "$549k" and
  "٥٤٩ ألف" are one number (`number_values`, `new_numbers`).
- A sentence is in the wrong language when its ordinary words are, not its
  letters: names stay as the source writes them (`wrong_language`).
- `unit_of` says what a number counts, so a chart never puts percentages and
  dollars on one axis.
"""

import re

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٬٫", "01234567890123456789,.")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_NAME = re.compile(r"\b[A-Z][A-Za-z]{2,}")


def numbers_in(text: str) -> set[str]:
    return set(_NUMBER.findall(text.translate(_DIGITS)))


_SCALED = re.compile(
    r"(\d+(?:[.,]\d+)*)\s*(thousand|million|billion|bn|k|m|b|ألف|آلاف|مليون|ملايين|مليار)?(?![a-z])",
    re.IGNORECASE,
)
_SCALE = {
    "k": 1e3,
    "thousand": 1e3,
    "ألف": 1e3,
    "آلاف": 1e3,
    "m": 1e6,
    "million": 1e6,
    "مليون": 1e6,
    "ملايين": 1e6,
    "b": 1e9,
    "bn": 1e9,
    "billion": 1e9,
    "مليار": 1e9,
}


def _number(digits: str) -> float | None:
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", digits):
        digits = digits.replace(",", "")
    try:
        return float(digits.replace(",", "."))
    except ValueError:
        return None


def number_values(text: str) -> list[tuple[str, float, float]]:
    """Each number in *text*: as written, its value, and its value with the
    scale word after it ("$549k" -> 549 and 549000)."""
    found = []
    for match in _SCALED.finditer(text.translate(_DIGITS)):
        value = _number(match.group(1))
        if value is not None:
            scale = _SCALE.get((match.group(2) or "").casefold(), 1)
            found.append((match.group(0).strip(), value, value * scale))
    return found


def new_numbers(new: str, context: str) -> list[str]:
    """Numbers in *new* whose value *context* never gives, in any spelling:
    "549,000", "$549k" and "٥٤٩ ألف" are one number."""
    known = [v for _, plain, scaled in number_values(context) for v in (plain, scaled)]

    def seen(value: float) -> bool:
        return any(abs(value - k) <= 0.005 * max(abs(k), 1) for k in known)

    return sorted({raw for raw, plain, scaled in number_values(new) if not (seen(scaled) or seen(plain))})


def new_facts(new: str, context: str) -> list[str]:
    """Numbers and capitalised names in *new* that *context* does not contain.

    The guard on a rewrite: shortening a bullet is welcome, adding a figure or
    a name its source never gave is a hallucination with a citation on it.
    The first word is skipped -- it is capitalised for being first.
    """
    found = new_numbers(new, context)
    lowered = context.casefold()
    words = _NAME.findall(new)
    first = new.strip().split(" ", 1)[0] if new.strip() else ""
    found += [w for w in words if w != first and w.casefold() not in lowered]
    return found


def wrong_language(text: str, language: str) -> bool:
    """Whether *text* is written in another language than the deck's.

    Counted in words, not letters: names stay as the source writes them, so
    an Arabic bullet may be half Latin letters ("تأسست Northwind Outfitters عام
    1998 في Kelby") and still be Arabic. A capitalised Latin word is taken for
    a name; an English sentence is told by its ordinary lower-case words.
    """
    if language not in ("ar", "en"):
        return False
    tokens = text.split()
    arabic = sum(1 for w in tokens if _ARABIC.search(w))
    latin = [w for w in tokens if _LATIN.search(w) and not _ARABIC.search(w)]
    plain = sum(1 for w in latin if w.strip("\"'(«“").islower())
    if language == "ar":
        return plain >= 1 and plain > arabic
    return arabic >= 2 and arabic > len(latin)


_WORD = re.compile(r"[^\W_]+")
_ARABIC = re.compile(r"[؀-ۿ]")
_LATIN = re.compile(r"[A-Za-z]")


def words(text: str) -> list[str]:
    return _WORD.findall(text.casefold())


_CURRENCIES = {
    "usd": (r"\$", r"\busd\b", r"\bdollars?\b", "دولار"),
    "eur": ("€", r"\beur\b", r"\beuros?\b", "يورو"),
    "gbp": ("£", r"\bgbp\b", r"\bpounds?\b", "جنيه إسترليني"),
    "egp": (r"\begp\b", "جنيه"),
    "sar": (r"\bsar\b", "ريال"),
    "aed": (r"\baed\b", "درهم"),
    "jpy": ("¥", r"\bjpy\b", r"\byen\b"),
}
_CURRENCY = [(code, re.compile("|".join(signs), re.IGNORECASE)) for code, signs in _CURRENCIES.items()]
_PERCENT = re.compile(r"%|٪|\bper ?cent\b|بالمئة|في المئة|بالمائة", re.IGNORECASE)


def unit_of(text: str) -> str:
    """What the number in *text* counts: "percent", a currency ("usd", "eur",
    ...) or "count". Two numbers chart together only in the same unit."""
    if _PERCENT.search(text):
        return "percent"
    for code, pattern in _CURRENCY:
        if pattern.search(text):
            return code
    return "count"
