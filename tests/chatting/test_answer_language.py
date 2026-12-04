"""The answer's language is named in the request, just before the model answers.

gemma3:4b answered an Arabic question in English after an English history
until this line was there (see services/rag/answer_language.py).
"""

import pytest

from application.prompts import TemplateParser
from application.services.rag.answer_language import (
    answer_language,
    with_answer_language,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ما موضوع هذا الدفتر؟", "ar"),
        ("What is this notebook about?", "en"),
        ("اشرح لي الـ API باختصار", "ar"),
        ("Qu'est-ce que c'est, déjà ?", None),
        ("2024", None),
        ("", None),
    ],
)
def test_answer_language(text, expected):
    assert answer_language(text) == expected


def test_line_goes_just_before_the_closing_label():
    parser = TemplateParser(lang="en")
    footer = parser.get("rag", "footer_prompt", {"question": "ما موضوع هذا الدفتر؟"})

    lines = with_answer_language(parser, footer, "ما موضوع هذا الدفتر؟").splitlines()

    assert lines[-1] == "Response:"
    assert lines[-2] == "Write your answer in Arabic."


def test_arabic_locale_names_english_in_arabic():
    parser = TemplateParser(lang="ar")
    footer = parser.get("rag", "footer_prompt", {"question": "What is this about?"})

    lines = with_answer_language(parser, footer, "What is this about?").splitlines()

    assert lines[-1] == "الاستجابة:"
    assert lines[-2] == "اكتب إجابتك باللغة الإنجليزية."


def test_bare_question_gets_the_line_after_it():
    parser = TemplateParser(lang="en")

    prompt = with_answer_language(parser, "كيف حالك؟", "كيف حالك؟")

    assert prompt == "كيف حالك؟\n\nWrite your answer in Arabic."


def test_no_line_when_the_language_is_unclear():
    parser = TemplateParser(lang="en")

    assert with_answer_language(parser, "Ça va ?", "Ça va ?") == "Ça va ?"


def test_every_locale_has_both_lines():
    for lang in ("en", "ar"):
        parser = TemplateParser(lang=lang)
        assert parser.get("rag", "answer_in_ar")
        assert parser.get("rag", "answer_in_en")
