"""Word, PowerPoint, epub and html uploads become markdown at upload."""

import pytest

from application.services.ingest.document_convert import html_to_markdown, to_markdown
from shared.enums import AssetType
from shared.exceptions import InvalidFileError
from tests.support.documents import a_docx, a_pptx, an_epub


def test_a_word_document_keeps_its_headings_and_paragraphs():
    data = a_docx(("Heading1", "Quarterly results"), ("", "Revenue rose by ten percent."))
    markdown = to_markdown(data, AssetType.DOCX, "report.docx")
    assert "# Quarterly results" in markdown
    assert "Revenue rose by ten percent." in markdown


def test_each_slide_is_its_own_section_with_its_notes():
    data = a_pptx(("Intro", ["First point", "Second point"]), ("Results", ["Up 10%"]), notes={1: "Mention Q4."})
    markdown = to_markdown(data, AssetType.PPTX, "deck.pptx")
    assert "## Slide 1: Intro" in markdown
    assert "- First point" in markdown and "- Second point" in markdown
    assert "## Slide 2: Results" in markdown
    assert "> Notes: Mention Q4." in markdown
    assert markdown.index("Slide 1") < markdown.index("Slide 2")


def test_a_slide_title_is_the_heading_not_also_a_bullet():
    data = a_pptx(("Launch plan", ["Ships in March"]))
    markdown = to_markdown(data, AssetType.PPTX, "deck.pptx")
    assert "## Slide 1: Launch plan" in markdown
    assert "- Launch plan" not in markdown


def test_an_epub_is_read_in_spine_order():
    data = an_epub(("Chapter One", "It begins."), ("Chapter Two", "It ends."))
    markdown = to_markdown(data, AssetType.EPUB, "book.epub")
    assert "# Chapter One" in markdown and "It ends." in markdown
    assert markdown.index("Chapter One") < markdown.index("Chapter Two")


def test_an_html_file_drops_scripts_and_keeps_structure():
    page = (
        b"<html><head><title>T</title><script>evil()</script></head><body><h2>Part</h2><p>Body text.</p></body></html>"
    )
    markdown = to_markdown(page, AssetType.HTML, "page.html")
    assert "evil" not in markdown
    assert "Part" in markdown and "Body text." in markdown


def test_html_lists_tables_and_comments():
    markdown = html_to_markdown(
        "<body><!-- hidden --><ul><li>a<ul><li>b</li></ul></li><li>c</li></ul>"
        "<table><tr><th>x</th><th>y</th></tr><tr><td>1</td><td>2|3</td></tr></table></body>"
    )
    assert "hidden" not in markdown
    assert "- a\n  - b\n- c" in markdown
    assert "| x | y |\n| --- | --- |\n| 1 | 2\\|3 |" in markdown


@pytest.mark.parametrize("asset_type", [AssetType.DOCX, AssetType.PPTX, AssetType.EPUB])
def test_a_file_that_is_not_what_it_claims_is_refused(asset_type):
    with pytest.raises(InvalidFileError):
        to_markdown(b"not a zip at all", asset_type, "broken")


def test_a_document_with_no_text_is_refused():
    with pytest.raises(InvalidFileError, match="No text"):
        to_markdown(b"<html><body>   </body></html>", AssetType.HTML, "empty.html")
