"""Deciding whether an answer is right.

MMLongBench-Doc: a judge model copies the short answer out of the reply, then
fixed rules compare it with the reference. The rules follow the ones published
with the dataset (exact integers, floats within 1% or a factor of 100 for a
percentage, strings by edit distance, lists item by item), written again here.

FinanceBench: a judge model reads the question, the reference and the reply,
and says correct, wrong or refused, the three outcomes its paper reports.
"""

from __future__ import annotations

import ast
import json
import re
from math import isclose

import httpx

NOT_ANSWERABLE = "Not answerable"
FAILED = "Fail to answer"

EXTRACT = """You are given a question about a document and an assistant's reply. Copy out the reply's final answer.

Rules:
- Use only what the reply says. Do not answer the question yourself and do not correct the reply.
- If the reply says the document or sources do not contain the answer, write exactly: {not_answerable}
- If the reply gives no usable answer for another reason, write exactly: {failed}
- If the reply says something is missing but still gives a value or name that answers the question, that is its answer.
- If the question asks for several things, copy the reply's answer to each of them, in the order asked.
- Otherwise write the shortest form of the answer, with no explanation. The expected form is: {form}

Question: {question}

Reply:
{reply}"""

FORMS = {
    "Int": "a whole number, digits only",
    "Float": "a number, digits only, without a unit",
    "Str": "a short phrase or name",
    "List": 'a JSON list of short items, such as ["a", "b"]',
    "None": "a short phrase, or the not-answerable text",
}

VERDICT = """You grade an assistant's reply to a question about a company's financial filing.

- correct: the reply reaches the same conclusion as the reference answer. Rounding, units ($1,577 million and $1.577
  billion), wording and extra detail do not matter.
- wrong: the reply commits to an answer that differs from the reference.
- refused: the reply says it cannot find or determine the answer, and commits to none.

Question: {question}

Reference answer: {reference}

Reply:
{reply}

Give your reason in one sentence, then the verdict."""


class Judge:
    """A local Ollama model, held to a JSON shape and to temperature 0."""

    def __init__(self, model: str, base_url: str, timeout: float = 300) -> None:
        self.model = model
        self.http = httpx.Client(base_url=base_url, timeout=timeout)

    def _ask(self, prompt: str, schema: dict) -> dict:
        response = self.http.post(
            "/api/chat",
            json={
                "model": self.model,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "think": False,
                "format": schema,
                "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 600},
            },
        )
        response.raise_for_status()
        return json.loads(response.json()["message"]["content"])

    def extract(self, question: str, reply: str, form: str) -> str:
        prompt = EXTRACT.format(
            question=question,
            reply=reply[-8000:],
            form=FORMS.get(form, FORMS["Str"]),
            not_answerable=NOT_ANSWERABLE,
            failed=FAILED,
        )
        schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}
        return self._ask(prompt, schema)["answer"].strip()

    def verdict(self, question: str, reference: str, reply: str) -> dict:
        schema = {
            "type": "object",
            "properties": {
                "reason": {"type": "string"},
                "verdict": {"type": "string", "enum": ["correct", "wrong", "refused"]},
            },
            "required": ["reason", "verdict"],
        }
        prompt = VERDICT.format(question=question, reference=reference, reply=reply[-8000:])
        return self._ask(prompt, schema)


# --- the MMLongBench rules -----------------------------------------------------------------

_UNITS = re.compile(r"\s*(miles?|million|billion|thousand|percent|%)$")
_EXACT = re.compile(r"https?://|\.(py|ipynb)$|^page\b|^\d+(-\d+|\s\d+)?$|a\.m\.|p\.m\.|^\d{4}[-\s]\d{2}|@")


def _clean(value) -> str:
    text = _UNITS.sub("", str(value).lower().strip()).strip()
    text = re.sub(r"\s*\([^)]*\)", "", text).strip() or text
    return text.strip("'\"").strip().lstrip("$").rstrip("%").strip()


def _number(value) -> float | None:
    try:
        return float(_clean(value).replace(",", ""))
    except ValueError:
        return None


def _similarity(left: str, right: str) -> float:
    """1 minus the normalised edit distance; 0 when more than half differs."""
    if not left and not right:
        return 1.0
    row = list(range(len(right) + 1))
    for i, a in enumerate(left, start=1):
        previous, row[0] = row[0], i
        for j, b in enumerate(right, start=1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (a != b))
    similarity = 1 - row[-1] / max(len(left), len(right))
    return similarity if similarity > 0.5 else 0.0


def _items(value) -> list[str]:
    if isinstance(value, str):
        try:
            value = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            value = [part for part in re.split(r"[,;\n]", value.strip("[] ")) if part.strip()]
    return sorted(_clean(item) for item in (value if isinstance(value, (list, tuple)) else [value]))


def _same_text(reference: str, given: str) -> float:
    if _EXACT.search(reference):
        return float(reference == given)
    return _similarity(reference, given)


def rule_score(reference: str, given: str, form: str) -> float:
    """0..1 for a short answer against the reference, by the answer's type."""
    unanswered = {NOT_ANSWERABLE.lower(), FAILED.lower()}
    if reference.lower() in unanswered or given.lower() in unanswered:
        return float(reference.lower() == given.lower())

    if form in ("Int", "Float"):
        right, got = _number(reference), _number(given)
        if right is None or got is None:
            return 0.0
        if form == "Int":
            return float(right == got)
        return float(any(isclose(got, wanted, rel_tol=0.01) for wanted in (right, right / 100, right * 100)))

    if form == "List":
        wanted, got_items = _items(reference), _items(given)
        if len(wanted) != len(got_items):
            return 0.0
        return min((_same_text(a, b) for a, b in zip(wanted, got_items)), default=0.0)

    return _same_text(_clean(reference), _clean(given))
