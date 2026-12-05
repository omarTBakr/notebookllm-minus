"""Application-level enums: the locales the prompts are written in, how the
application logs, the messages it hands back over HTTP, and a notebook's
web search mode."""

from .lang import Language
from .logs import LogFormat, LogLevel
from .responses import FileStatus
from .web_search import WebSearchMode

__all__ = [
    "FileStatus",
    "Language",
    "LogFormat",
    "LogLevel",
    "WebSearchMode",
]
