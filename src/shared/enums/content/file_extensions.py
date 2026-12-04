from enum import Enum


class FileExtension(str, Enum):
    TXT = ".txt"
    PDF = ".pdf"
    XLSX = ".xlsx"
    MD = ".md"
    CSV = ".csv"
    # Converted to markdown at upload (document_convert.py), then read as text.
    DOCX = ".docx"
    PPTX = ".pptx"
    EPUB = ".epub"
    HTML = ".html"
    HTM = ".htm"


#: Extensions whose stored bytes are markdown converted at upload.
CONVERTED_EXTENSIONS = frozenset(
    {FileExtension.DOCX, FileExtension.PPTX, FileExtension.EPUB, FileExtension.HTML, FileExtension.HTM}
)


class PdfLoader(str, Enum):
    """Which library extracts text from a PDF.

    They are not interchangeable on right-to-left text — see the measurements
    against PDF_LOADER in utils/config.py before changing this.
    """

    PYPDF = "pypdf"  # fast, correct RTL order, drops some glyphs
    PDFPLUMBER = "pdfplumber"  # better Latin tables; RTL comes out REVERSED
    PYMUPDF = "pymupdf"  # loses no glyphs, ~19x slower
