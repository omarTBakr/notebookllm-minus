from enum import Enum


class AssetType(str, Enum):
    TEXT = "text"
    MARKDOWN = "markdown"
    AUDIO = "audio"
    IMAGE = "image"
    PDF = "pdf"
    DOCX = "docx"
    PPTX = "pptx"
    EPUB = "epub"
    XLSX = "xlsx"
    CSV = "csv"
    HTML = "html"
    JSON = "json"
    XML = "xml"
    # A video's transcript, added from a YouTube link. No MIME type maps here:
    # it only ever arrives through the link route, which names it directly.
    YOUTUBE = "youtube"
    OTHER = "other"

    # Maps every known MIME type to the matching enum member.
    # Defined at class level so it is built once and shared.
    _mime_map_: dict[str, "AssetType"]  # populated after class body

    @classmethod
    def from_content_type(cls, content_type: str | None) -> "AssetType":
        """Return the AssetType that matches *content_type*, or OTHER."""
        return cls._mime_map_.get(content_type or "", cls.OTHER)


# Build the reverse-lookup table after the class exists so we can reference
# enum members by name without forward-declaration gymnastics.
AssetType._mime_map_ = {
    "application/pdf": AssetType.PDF,
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": AssetType.DOCX,
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": AssetType.PPTX,
    "application/epub+zip": AssetType.EPUB,
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": AssetType.XLSX,
    "text/csv": AssetType.CSV,
    "text/plain": AssetType.TEXT,
    "text/markdown": AssetType.MARKDOWN,
    "text/x-markdown": AssetType.MARKDOWN,
    "text/html": AssetType.HTML,
    "application/json": AssetType.JSON,
    "application/xml": AssetType.XML,
    "text/xml": AssetType.XML,
    "image/jpeg": AssetType.IMAGE,
    "image/png": AssetType.IMAGE,
    "image/gif": AssetType.IMAGE,
    "image/webp": AssetType.IMAGE,
    "audio/mpeg": AssetType.AUDIO,
    "audio/wav": AssetType.AUDIO,
}


#: The MIME type of each uploadable extension, for an upload whose browser sent
#: no useful Content-Type (an empty one, or application/octet-stream: common
#: for .epub and .md on Linux).
MIME_BY_EXTENSION: dict[str, str] = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".epub": "application/epub+zip",
    ".html": "text/html",
    ".htm": "text/html",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

#: Content types a browser sends when it does not know.
GENERIC_CONTENT_TYPES = frozenset({"", "application/octet-stream", "binary/octet-stream"})
