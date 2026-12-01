"""Briefing reports: findings that cite a page, arranged into titled sections.

Built in two passes, like the mind map. The batches produce findings exactly as
they produce cards, so the report fills while it is read. Sections, a title and
the summary at the top need the whole notebook, so `finalize` sees every
finding at once, asks for an outline, and stamps each item with its section.

The report's title and summary ride on the first item (``report_title``,
``report_summary``) rather than on an item of their own: every item in a set
cites a chunk, and a header that cites nothing would be the one exception every
reader of the set had to know about.
"""

from data.models import ReportOutline, ReportPointSet
from shared.enums import ArtifactKind
from shared.utils import get_logger, get_settings

from ..llm.structured_generation import generate_structured
from .ArtifactService import ArtifactService

logger = get_logger(__name__)

#: Findings the outline call is shown, and characters of each one's text.
MAX_OUTLINE_POINTS = 200
POINT_PREVIEW_CHARS = 240


class ReportService(ArtifactService):
    schema = ReportPointSet
    prompt_key = "report_prompt"
    field = "points"
    kind = ArtifactKind.REPORT

    async def finalize(self, client, parser, items: list[dict]) -> list[dict] | None:
        if not items:
            return None

        considered = items[:MAX_OUTLINE_POINTS]
        points = "\n".join(
            parser.get(
                "studio",
                "report_point_prompt",
                {"num": num, "heading": item["heading"], "text": item["text"][:POINT_PREVIEW_CHARS]},
            )
            for num, item in enumerate(considered, start=1)
        )
        prompt = parser.get("studio", "report_outline_prompt", {"points": points})

        outline = await generate_structured(client, prompt, ReportOutline, max_tokens=get_settings().STUDIO_MAX_TOKENS)

        return arrange_report(items, outline, other=parser.get("studio", "report_other_section"))


def arrange_report(items: list[dict], outline: ReportOutline, other: str) -> list[dict]:
    """Stamp each finding with its section, order them section by section, title the first.

    Members are 1-based positions in *items*; a number out of range is ignored
    and a finding claimed twice stays in its first section. Findings no section
    claims go to *other* rather than disappearing: each one cites a real page.
    """
    section_of: dict[int, str] = {}
    order: list[str] = []

    for section in outline.sections:
        heading = section.heading.strip()
        order.append(heading)
        for member in section.members:
            if 1 <= member <= len(items) and member not in section_of:
                section_of[member] = heading

    if len(section_of) < len(items):
        logger.info("Report: %d of %d finding(s) placed under %r", len(items) - len(section_of), len(items), other)
        order.append(other)

    rank = {heading: at for at, heading in enumerate(order)}
    stamped = [
        {k: v for k, v in item.items() if k not in ("report_title", "report_summary")}
        | {"section": section_of.get(num, other)}
        for num, item in enumerate(items, start=1)
    ]
    arranged = sorted(stamped, key=lambda item: rank[item["section"]])

    arranged[0] = arranged[0] | {"report_title": outline.title.strip(), "report_summary": outline.summary.strip()}
    return arranged
