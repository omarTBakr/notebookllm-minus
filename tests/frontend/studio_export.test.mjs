// Reports and data tables: their shape and their exports.
//
//     node --test tests/frontend/*.test.mjs

import test from "node:test";
import assert from "node:assert/strict";

import {
  csvField,
  reportMarkdown,
  reportShape,
  tableCsv,
  tableShape,
} from "../../src/presentation/web/static/js/studio_export.js";

const finding = (n, section) => ({ heading: `H${n}`, text: `T${n}.`, chunk_order: n, asset_id: "a", section });

test("a finished report reads title, summary, then sections in order", () => {
  const items = [
    { ...finding(1, "Background"), report_title: "Title", report_summary: "Sum." },
    finding(2, "Background"),
    finding(3, "Results"),
  ];
  const shape = reportShape(items);
  assert.equal(shape.title, "Title");
  assert.deepEqual(shape.sections.map((s) => [s.heading, s.items.length]), [["Background", 2], ["Results", 1]]);
});

test("a report still being written is one untitled section", () => {
  const shape = reportShape([finding(1), finding(2)]);
  assert.equal(shape.title, "");
  assert.deepEqual(shape.sections.map((s) => s.heading), [""]);
});

test("the markdown export numbers every finding and lists its source", () => {
  const items = [{ ...finding(1, "A"), report_title: "R", report_summary: "S." }, finding(2, "A")];
  const md = reportMarkdown(items, (item) => `doc.pdf #${item.chunk_order}`);
  assert.match(md, /^# R\n\nS\.\n\n## A\n\n\*\*H1\.\*\* T1\. \[1\]/);
  assert.match(md, /\[2\] doc\.pdf #2\n$/);
});

test("a pivoted table has the subject first and one column per heading", () => {
  const rows = [
    { subject: "Oslo", columns: ["Pop"], cells: { Pop: { value: "700k", asset_id: "a", chunk_order: 1 } } },
    { subject: "Bergen", cells: {} },
  ];
  const shape = tableShape(rows);
  assert.equal(shape.wide, true);
  assert.deepEqual(shape.columns, ["Subject", "Pop"]);
  assert.deepEqual(shape.rows[1].map((c) => c.value), ["Bergen", ""]);
});

test("facts not yet pivoted show as subject, attribute, value", () => {
  const shape = tableShape([{ subject: "Oslo", attribute: "Pop", value: "700k", asset_id: "a", chunk_order: 1 }]);
  assert.equal(shape.wide, false);
  assert.deepEqual(shape.rows[0].map((c) => c.value), ["Oslo", "Pop", "700k"]);
  assert.equal(shape.rows[0][2].asset_id, "a");
});

test("CSV quotes what needs quoting and defuses formulas", () => {
  assert.equal(csvField('a "b", c'), '"a ""b"", c"');
  assert.equal(csvField("=SUM(A1)"), "'=SUM(A1)");
  assert.equal(csvField("-5"), "'-5");
  assert.equal(tableCsv({ columns: ["x", "y"], rows: [[{ value: 1 }, { value: "line\nbreak" }]] }), 'x,y\r\n1,"line\nbreak"\r\n');
});
