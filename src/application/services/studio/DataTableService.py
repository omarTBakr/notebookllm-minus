"""Data tables: facts that cite a page, pivoted into subjects by columns.

The batches produce one fact per item -- a subject, an attribute, a value --
so a long-format table fills while it is read. The columns need the whole
notebook: the same attribute arrives under several names ("Population",
"Inhabitants", "pop."), and only a pass that sees every name can tell. So
`finalize` asks once which names belong under which heading, and the pivot is
done here, in code, so every cell keeps the citation of the fact it came from.

A failed final pass keeps the long-format facts, which still read as a table.
"""

from data.models import TableColumns, TableFactSet
from shared.enums import ArtifactKind
from shared.utils import get_logger, get_settings

from ..llm.structured_generation import generate_structured
from .ArtifactService import ArtifactService

logger = get_logger(__name__)

#: Distinct attribute names the column call is shown.
MAX_ATTRIBUTES = 150
#: Columns kept after the subject column, the most-filled first.
MAX_COLUMNS = 8


class DataTableService(ArtifactService):
    schema = TableFactSet
    prompt_key = "datatable_prompt"
    field = "facts"
    kind = ArtifactKind.DATA_TABLE
    # One fact is small; three per ten summaries would leave the table empty.
    items_per_batch = 8

    async def finalize(self, client, parser, items: list[dict]) -> list[dict] | None:
        if not items:
            return None

        names = distinct_attributes(items)[:MAX_ATTRIBUTES]
        listing = "\n".join(
            parser.get("studio", "datatable_attribute_prompt", {"num": num, "attribute": name})
            for num, name in enumerate(names, start=1)
        )
        prompt = parser.get("studio", "datatable_columns_prompt", {"attributes": listing})

        columns = await generate_structured(client, prompt, TableColumns, max_tokens=get_settings().STUDIO_MAX_TOKENS)

        return pivot(items, names, columns)


def _key(text: str) -> str:
    return " ".join((text or "").split()).casefold()


def distinct_attributes(items: list[dict]) -> list[str]:
    """Each attribute name once, in the order first met, compared without case or spacing."""
    seen: dict[str, str] = {}
    for item in items:
        seen.setdefault(_key(item.get("attribute", "")), item.get("attribute", "").strip())
    return [name for key, name in seen.items() if key]


def pivot(items: list[dict], names: list[str], columns: TableColumns) -> list[dict] | None:
    """One row per subject, one cell per column, each cell citing its fact.

    A subject's first value for a column wins; a later one is a repeat or a
    contradiction, and the first is what the document said first. Columns are
    kept most-filled first, at most MAX_COLUMNS. None when nothing could be
    pivoted, which keeps the facts as they were.
    """
    column_of: dict[str, str] = {}
    headings: list[str] = []
    for column in columns.columns:
        heading = column.heading.strip()
        headings.append(heading)
        for member in column.members:
            if 1 <= member <= len(names):
                column_of.setdefault(_key(names[member - 1]), heading)

    rows: dict[str, dict] = {}
    for item in items:
        heading = column_of.get(_key(item.get("attribute", "")))
        if heading is None:
            continue
        subject_key = _key(item.get("subject", ""))
        row = rows.setdefault(
            subject_key,
            {
                "subject": item["subject"].strip(),
                "cells": {},
                # The row cites where its subject first appeared.
                "chunk_order": item["chunk_order"],
                "asset_id": item.get("asset_id"),
            },
        )
        row["cells"].setdefault(
            heading,
            {"value": item["value"].strip(), "chunk_order": item["chunk_order"], "asset_id": item.get("asset_id")},
        )

    if not rows:
        logger.warning("Data table: no fact matched a column; keeping the facts as they are")
        return None

    filled = {heading: sum(heading in row["cells"] for row in rows.values()) for heading in headings}
    kept = sorted((h for h in headings if filled[h]), key=lambda h: (-filled[h], headings.index(h)))[:MAX_COLUMNS]
    kept.sort(key=headings.index)  # back to the order the model gave

    table = []
    for row in rows.values():
        cells = {heading: cell for heading, cell in row["cells"].items() if heading in kept}
        if cells:
            table.append(row | {"cells": cells})

    if not table:
        return None

    table[0] = table[0] | {"columns": kept}
    return table
