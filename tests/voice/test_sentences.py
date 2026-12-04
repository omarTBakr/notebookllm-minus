"""When enough of a streamed answer has arrived to speak it."""

from application.services.voice import SentenceBuffer


def feed_all(buffer, deltas):
    out = []
    for delta in deltas:
        out += buffer.feed(delta)
    return out


def test_sentences_come_out_as_soon_as_they_end():
    buffer = SentenceBuffer(min_chars=1)
    assert buffer.feed("The first sentence is here") == []
    assert buffer.feed(". And the second") == ["The first sentence is here."]
    assert buffer.flush() == "And the second"


def test_decimals_and_mid_word_dots_do_not_end_a_sentence():
    buffer = SentenceBuffer(min_chars=1)
    assert feed_all(buffer, ["It costs 3.5 dollars", " (see fig.2) today. ", "Next"]) == [
        "It costs 3.5 dollars (see fig.2) today."
    ]


def test_arabic_question_mark_and_line_breaks_end_sentences():
    buffer = SentenceBuffer(min_chars=1)
    assert feed_all(buffer, ["هل هذا صحيح؟ ", "نعم\n", "بالتأكيد"]) == ["هل هذا صحيح؟", "نعم"]
    assert buffer.flush() == "بالتأكيد"


def test_a_very_short_sentence_waits_for_the_next():
    buffer = SentenceBuffer(min_chars=24)
    assert buffer.feed("Yes. ") == []
    assert buffer.feed("That is exactly what the paper says. ") == ["Yes. That is exactly what the paper says."]


def test_closing_quotes_stay_with_their_sentence():
    buffer = SentenceBuffer(min_chars=1)
    assert buffer.feed('He said "stop." Then') == ['He said "stop."']


def test_flush_empties_the_buffer():
    buffer = SentenceBuffer()
    buffer.feed("tail")
    assert buffer.flush() == "tail"
    assert buffer.flush() == ""


def test_typed_text_language_follows_its_script():
    from application.services.voice import script_lang

    assert script_lang("ما هو الاستنتاج؟") == "ar"
    assert script_lang("What is the conclusion?") == "en"
    assert script_lang("ما معنى RAG في هذا البحث") == "ar"
    assert script_lang("12345") == "en"
