from enum import Enum


class WebSearchMode(str, Enum):
    """A notebook's "Ground with web search" setting.

    * ``off``: the web is never searched.
    * ``auto``: the query planner decides, question by question, whether the
      answer needs the web (QueryPlan.web); a question the notebook's own
      sources return nothing for is searched too.
    * ``always``: every question that is not small talk is searched (what the
      setting did when it was an on/off switch).
    """

    OFF = "off"
    AUTO = "auto"
    ALWAYS = "always"

    @classmethod
    def parse(cls, value) -> "WebSearchMode":
        """The mode for *value*: a mode, its name, or a legacy on/off bool.

        Notebooks and clients from before the three modes stored and sent a
        bool; ``True`` meant "search every question", so it reads as ALWAYS.
        None reads as OFF. Anything else raises ValueError.
        """
        if isinstance(value, cls):
            return value
        if value is None or value is False:
            return cls.OFF
        if value is True:
            return cls.ALWAYS
        if isinstance(value, str):
            return cls(value.strip().lower())
        raise ValueError(f"not a web search mode: {value!r}")
