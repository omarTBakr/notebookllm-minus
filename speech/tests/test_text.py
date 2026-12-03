"""Replies are cut into sentences that can be spoken one at a time."""

from speech_service.text import clean_for_speech, split_sentences


def test_english_sentences_split_on_their_punctuation():
    assert split_sentences("The battery is 750 Wh. The range is 100 km! Is that enough?") == [
        "The battery is 750 Wh.",
        "The range is 100 km!",
        "Is that enough?",
    ]


def test_arabic_question_mark_and_full_stop_end_sentences():
    assert split_sentences("ما مدى البطارية؟ حوالي مئة كيلومتر. هذا جيد") == [
        "ما مدى البطارية؟",
        "حوالي مئة كيلومتر.",
        "هذا جيد",
    ]


def test_decimals_and_abbreviations_stay_in_their_sentence():
    assert split_sentences("It weighs 3.5 kg, e.g. less than Dr. Lee's bike. Good.") == [
        "It weighs 3.5 kg, e.g. less than Dr. Lee's bike.",
        "Good.",
    ]


def test_markdown_and_citations_are_not_read_aloud():
    assert clean_for_speech("**Range** is 100 km [1, 2].") == "Range is 100 km."
    assert split_sentences("- First point\n- Second point") == ["First point", "Second point"]


def test_a_very_long_sentence_is_cut_at_a_comma():
    sentence = ", ".join(["a clause of some length"] * 20) + "."
    parts = split_sentences(sentence, max_chars=80)
    assert len(parts) > 1 and all(len(part) <= 80 for part in parts)
    assert " ".join(parts).replace(" ", "") == sentence.replace(" ", "")


def test_an_arabic_comma_is_a_cut_point_too():
    sentence = "، ".join(["جملة طويلة إلى حد ما"] * 20)
    assert len(split_sentences(sentence, max_chars=60)) > 1


def test_empty_text_has_no_sentences():
    assert split_sentences("   \n ") == []
