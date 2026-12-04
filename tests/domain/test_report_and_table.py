"""The pure parts of reports and data tables: arranging findings, pivoting facts."""

from application.services.studio.DataTableService import distinct_attributes, pivot
from application.services.studio.ReportService import arrange_report
from data.models import ReportOutline, TableColumns


def finding(n):
    return {"heading": f"H{n}", "text": f"T{n}", "chunk_order": n, "asset_id": "a"}


def test_a_finding_claimed_twice_stays_in_its_first_section_and_none_is_lost():
    outline = ReportOutline(
        title="T",
        summary="S",
        sections=[{"heading": "A", "members": [1, 2, 99]}, {"heading": "B", "members": [2, 3]}],
    )
    arranged = arrange_report([finding(1), finding(2), finding(3), finding(4)], outline, other="Other")

    assert [item["section"] for item in arranged] == ["A", "A", "B", "Other"]
    assert arranged[0]["report_title"] == "T" and "report_title" not in arranged[1]


def test_arranging_again_moves_the_title_rather_than_copying_it():
    outline = ReportOutline(title="T2", summary="S2", sections=[{"heading": "B", "members": [2]}])
    first = [finding(1) | {"report_title": "old", "report_summary": "old"}, finding(2)]

    arranged = arrange_report(first, outline, other="Other")

    assert sum("report_title" in item for item in arranged) == 1
    assert arranged[0]["report_title"] == "T2"


def fact(subject, attribute, value, n=0):
    return {"subject": subject, "attribute": attribute, "value": value, "chunk_order": n, "asset_id": "a"}


def test_attribute_names_are_compared_without_case_or_spacing():
    names = distinct_attributes([fact("x", "Area", "1"), fact("y", " area ", "2"), fact("z", "Height", "3")])
    assert names == ["Area", "Height"]


def test_the_first_value_wins_and_unclaimed_attributes_are_dropped():
    items = [
        fact("Oslo", "Population", "700k", 1),
        fact("oslo", "Population", "701k", 2),  # same subject, a later value
        fact("Oslo", "Mayor", "someone", 3),  # no column claims it
        fact("Bergen", "Population", "290k", 4),
    ]
    names = distinct_attributes(items)
    columns = TableColumns(columns=[{"heading": "People", "members": [names.index("Population") + 1]}])

    table = pivot(items, names, columns)

    assert table[0]["columns"] == ["People"]
    assert [row["subject"] for row in table] == ["Oslo", "Bergen"]
    assert table[0]["cells"]["People"] == {"value": "700k", "chunk_order": 1, "asset_id": "a"}


def test_columns_are_capped_at_the_most_filled():
    items = [fact(f"s{i}", f"attr{j}", "v", i) for i in range(3) for j in range(10)]
    items += [fact("s0", "attr0", "dup", 0)]
    names = distinct_attributes(items)
    columns = TableColumns(columns=[{"heading": f"C{j}", "members": [j + 1]} for j in range(10)])

    table = pivot(items, names, columns)

    assert len(table[0]["columns"]) == 8


def test_nothing_pivotable_keeps_the_facts():
    items = [fact("x", "a", "1")]
    assert pivot(items, ["a"], TableColumns(columns=[{"heading": "C", "members": [5]}])) is None
