"""Word, PowerPoint, epub and html uploads, turned into markdown at upload.

Nothing downstream learns a new format. The stored bytes are markdown, so the
markdown loader, the structure-aware splitter, ``/locate``'s text ranges and
the markdown preview all work unchanged; the asset keeps its own type (DOCX,
PPTX, EPUB, HTML) so the Sources list still says what the file was. This is
the same move a link source makes when it stores an article as markdown.

- docx: mammoth to HTML (it keeps headings, lists and tables), then markdown.
- pptx: one ``## Slide n`` section per slide: its title, text, tables, notes.
- epub: the chapters in spine order, each XHTML file to markdown.
- html: trafilatura first, to drop navigation and boilerplate the way a link
  source does; the whole document when trafilatura finds too little.
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile

from lxml import etree
from lxml import html as lxml_html

from shared.enums import AssetType
from shared.exceptions import InvalidFileError

#: Asset types whose stored bytes are markdown converted at upload.
CONVERTED_TO_MARKDOWN = frozenset({AssetType.DOCX, AssetType.PPTX, AssetType.EPUB, AssetType.HTML})

#: Below this, trafilatura has kept a fragment of a page, not its text.
_MIN_EXTRACTED_CHARS = 200

_SKIP_TAGS = {"script", "style", "noscript", "template", "head", "svg"}
_BLOCK_TAGS = {"p", "div", "section", "article", "blockquote", "pre", "figure", "figcaption", "header", "footer"}


def to_markdown(data: bytes, asset_type: AssetType, filename: str = "") -> str:
    """*data* as markdown. Raises :class:`InvalidFileError` if no text comes out."""
    try:
        if asset_type is AssetType.DOCX:
            text = _docx(data)
        elif asset_type is AssetType.PPTX:
            text = _pptx(data)
        elif asset_type is AssetType.EPUB:
            text = _epub(data)
        elif asset_type is AssetType.HTML:
            text = _html_page(data)
        else:
            raise ValueError(f"{asset_type} is not converted to markdown")
    except InvalidFileError:
        raise
    except (zipfile.BadZipFile, KeyError, etree.XMLSyntaxError, ValueError) as exc:
        raise InvalidFileError(f"Could not read {filename or 'the file'} as {asset_type.value}: {exc}") from exc

    text = _tidy(text)
    if not text:
        raise InvalidFileError(f"No text found in {filename or 'the file'}")
    return text


# --- formats -------------------------------------------------------------------------


def _docx(data: bytes) -> str:
    import mammoth

    result = mammoth.convert_to_html(io.BytesIO(data))
    return html_to_markdown(result.value)


def _pptx(data: bytes) -> str:
    from pptx import Presentation

    deck = Presentation(io.BytesIO(data))
    sections = []

    for number, slide in enumerate(deck.slides, start=1):
        title_shape = slide.shapes.title
        title = title_shape.text_frame.text.strip() if title_shape is not None and title_shape.has_text_frame else ""
        # python-pptx hands out a new proxy object on every access, so the
        # title placeholder is recognised by its id, never by identity.
        title_id = title_shape.shape_id if title_shape is not None else None
        lines = [f"## Slide {number}" + (f": {title}" if title else "")]

        for shape in slide.shapes:
            if shape.shape_id == title_id:
                continue
            if shape.has_text_frame:
                for paragraph in shape.text_frame.paragraphs:
                    text = "".join(run.text for run in paragraph.runs).strip()
                    if text:
                        lines.append(("  " * paragraph.level) + f"- {text}")
            if getattr(shape, "has_table", False) and shape.has_table:
                rows = [[cell.text.strip() for cell in row.cells] for row in shape.table.rows]
                lines.append("")
                lines.extend(_table_rows(rows))
                lines.append("")

        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append("")
                lines.append(f"> Notes: {notes}")

        sections.append("\n".join(lines))

    return "\n\n".join(sections)


def _epub(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        container = etree.fromstring(book.read("META-INF/container.xml"))
        rootfile = container.find(".//{*}rootfile")
        if rootfile is None:
            raise ValueError("no rootfile in META-INF/container.xml")
        opf_path = rootfile.get("full-path")
        opf = etree.fromstring(book.read(opf_path))
        base = posixpath.dirname(opf_path)

        manifest = {item.get("id"): item.get("href") for item in opf.iterfind(".//{*}manifest/{*}item")}
        chapters = []
        for itemref in opf.iterfind(".//{*}spine/{*}itemref"):
            href = manifest.get(itemref.get("idref"))
            if not href:
                continue
            path = posixpath.normpath(posixpath.join(base, href))
            try:
                chapter = book.read(path)
            except KeyError:
                continue
            markdown = html_to_markdown(chapter)
            if markdown.strip():
                chapters.append(markdown)

    return "\n\n".join(chapters)


def _html_page(data: bytes) -> str:
    import trafilatura

    page = data.decode("utf-8", errors="replace")
    extracted = trafilatura.extract(
        page, output_format="markdown", include_tables=True, include_formatting=True, include_links=False
    )
    if extracted and len(extracted.strip()) >= _MIN_EXTRACTED_CHARS:
        title = trafilatura.extract_metadata(page)
        heading = title.title if title is not None and title.title else ""
        if heading and not extracted.lstrip().startswith("#"):
            return f"# {heading}\n\n{extracted}"
        return extracted
    return html_to_markdown(data)


# --- html to markdown ----------------------------------------------------------------


def html_to_markdown(source: bytes | str) -> str:
    """The text of an HTML document as markdown: headings, lists, tables, paragraphs.

    Deliberately small. It keeps the structure the splitter and the preview
    use, and drops styling and links.
    """
    if isinstance(source, str):
        source = source.encode("utf-8")
    if not source.strip():
        return ""
    root = lxml_html.fromstring(source)
    body = root.find(".//body")
    out: list[str] = []
    _walk(body if body is not None else root, out, depth=0)
    return "".join(out)


def _inline(element) -> str:
    """The text of *element* on one line."""
    # Comments and processing instructions have a non-string tag; their tail
    # is the parent's business.
    if not isinstance(element.tag, str) or element.tag in _SKIP_TAGS:
        return ""
    parts = [element.text or ""]
    for child in element:
        if child.tag == "br":
            parts.append(" ")
        else:
            parts.append(_inline(child))
        parts.append(child.tail or "")
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _walk(element, out: list[str], depth: int) -> None:
    if not isinstance(element.tag, str):  # a comment: its tail is the parent's
        return
    tag = element.tag

    if tag in _SKIP_TAGS:
        return

    if re.fullmatch(r"h[1-6]", tag):
        text = _inline(element)
        if text:
            out.append(f"\n\n{'#' * int(tag[1])} {text}\n\n")
        return

    if tag in ("ul", "ol"):
        if depth == 0:
            out.append("\n\n")
        for index, item in enumerate(element.iterfind("li"), start=1):
            marker = f"{index}." if tag == "ol" else "-"
            nested = [child for child in item if isinstance(child.tag, str) and child.tag in ("ul", "ol")]
            for child in nested:
                item.remove(child)
            text = _inline(item)
            if text:
                out.append(f"{'  ' * depth}{marker} {text}\n")
            for child in nested:
                _walk(child, out, depth + 1)
        if depth == 0:
            out.append("\n")
        return

    if tag == "table":
        rows = [[_inline(cell) for cell in row.iterfind("./*")] for row in element.iter("tr")]
        rows = [row for row in rows if any(row)]
        if rows:
            out.append("\n\n" + "\n".join(_table_rows(rows)) + "\n\n")
        return

    if tag in _BLOCK_TAGS:
        has_blocks = any(
            isinstance(child.tag, str) and (child.tag in _BLOCK_TAGS or child.tag in ("ul", "ol", "table"))
            for child in element
        )
        if not has_blocks:
            text = _inline(element)
            if text:
                out.append(f"\n\n{'> ' if tag == 'blockquote' else ''}{text}\n\n")
            return

    if element.text and element.text.strip():
        out.append(element.text.strip() + " ")
    for child in element:
        _walk(child, out, depth)
        if child.tail and child.tail.strip():
            out.append(child.tail.strip() + " ")


def _table_rows(rows: list[list[str]]) -> list[str]:
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    cells = [[cell.replace("|", "\\|") for cell in row] for row in rows]
    lines = ["| " + " | ".join(cells[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    lines.extend("| " + " | ".join(row) + " |" for row in cells[1:])
    return lines


def _tidy(text: str) -> str:
    text = text.replace("\r\n", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
