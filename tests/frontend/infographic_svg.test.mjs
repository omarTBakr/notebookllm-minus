// The infographic poster: its shape from the stored items, and the SVG drawn
// from it.
//
//     node --test tests/frontend/*.test.mjs

import test from "node:test";
import assert from "node:assert/strict";

import {
  WIDTH,
  infoMarkdown,
  infoShape,
  posterRtl,
  posterSvg,
  wrapText,
  xml,
} from "../../src/presentation/web/static/js/infographic_svg.js";

const THEME = {
  bg: "#0F1226",
  surface: "#1A1E3F",
  text: "#F4F5FB",
  muted: "#A9AECB",
  accent: "#8B7CFF",
  accent2: "#4FD1C5",
};

const ITEMS = [
  {
    text: "Revenue grew 18%",
    value: "18%",
    label: "growth",
    number: 18,
    unit: "percent",
    block: 0,
    block_type: "chart",
    chunk_order: 1,
    asset_id: "a",
    info_title: "Sales grew fast",
    info_subtitle: "Two reports",
    info_takeaway: "Online drove growth",
    info_language: "en",
    info_blocks: [
      { type: "chart", heading: "Rates", left_label: "", right_label: "" },
      { type: "compare", heading: "Then and now", left_label: "Before", right_label: "After" },
      { type: "timeline", heading: "Unused", left_label: "", right_label: "" },
    ],
  },
  { text: "Online share 36%", value: "36%", number: 36, unit: "percent", block: 0, block_type: "chart" },
  { text: "Returns 9%", value: "9%", number: 9, unit: "percent", block: 0, block_type: "chart" },
  { text: "Stores only", block: 1, block_type: "compare", side: "left" },
  { text: "Paper catalogues", block: 1, block_type: "compare", side: "left" },
  { text: "Online first", block: 1, block_type: "compare", side: "right" },
  { text: "Apps & <web>", block: 1, block_type: "compare", side: "right" },
];

test("the shape groups facts by block and drops empty blocks", () => {
  const shape = infoShape(ITEMS);
  assert.equal(shape.title, "Sales grew fast");
  assert.equal(shape.laidOut, true);
  assert.deepEqual(
    shape.blocks.map((b) => [b.type, b.facts.map((f) => f.n)]),
    [
      ["chart", [0, 1, 2]],
      ["compare", [3, 4, 5, 6]],
    ],
  );
});

test("facts with no layout become one list", () => {
  const shape = infoShape([{ text: "A" }, { text: "B" }], "More");
  assert.equal(shape.laidOut, false);
  assert.deepEqual(shape.blocks, [{ type: "points", heading: "More", facts: [{ item: { text: "A" }, n: 0 }, { item: { text: "B" }, n: 1 }] }]);
  assert.deepEqual(infoShape([]).blocks, []);
});

test("the poster holds the title, every fact, escaped, and the takeaway", () => {
  const { svg, height } = posterSvg(infoShape(ITEMS), THEME, { sources: ["report.pdf"] });
  for (const text of ["Sales grew fast", "Two reports", "Online drove growth", "Before", "After", "report.pdf"]) {
    assert.ok(svg.includes(text), text);
  }
  assert.ok(svg.includes("Apps &amp; &lt;web&gt;"));
  assert.ok(!svg.includes("<web>"));
  assert.equal((svg.match(/data-n="/g) ?? []).length, ITEMS.length, "every fact can be cited");
  assert.ok(svg.includes(`viewBox="0 0 ${WIDTH} ${height}"`));
});

test("bars are measured from the numbers, the largest the longest", () => {
  const { svg } = posterSvg(infoShape(ITEMS), THEME);
  const bars = [...svg.matchAll(/data-bar="([\d.]+)"/g)].map((m) => Number(m[1]));
  assert.equal(bars.length, 3);
  assert.ok(Math.abs(bars[0] / bars[1] - 18 / 36) < 0.01);
  assert.ok(Math.abs(bars[2] / bars[1] - 9 / 36) < 0.01);
});

test("more blocks make a taller poster", () => {
  const one = posterSvg(infoShape(ITEMS.slice(0, 3)), THEME).height;
  const two = posterSvg(infoShape(ITEMS), THEME).height;
  assert.ok(two > one);
});

test("an Arabic poster runs right to left and mirrors its boxes", () => {
  const arabic = [{ ...ITEMS[0], info_language: "ar", info_title: "نمو المبيعات" }, ...ITEMS.slice(1)];
  const shape = infoShape(arabic);
  assert.equal(posterRtl(shape), true);
  const rtl = posterSvg(shape, THEME).svg;
  const ltr = posterSvg(infoShape(ITEMS), THEME).svg;
  assert.ok(rtl.includes('direction="rtl"') && ltr.includes('direction="ltr"'));
  // The accent bar above the title: at the left edge, or at the right.
  assert.ok(ltr.includes('<rect x="64" y="64" width="96"'));
  assert.ok(rtl.includes(`<rect x="${WIDTH - 64 - 96}" y="64" width="96"`));
});

test("a poster with no stored language is judged by its text", () => {
  assert.equal(posterRtl(infoShape([{ text: "نمت الإيرادات بقوة هذا العام" }])), true);
  assert.equal(posterRtl(infoShape([{ text: "Revenue grew strongly" }])), false);
});

test("text wraps to the width and ends in an ellipsis past the last line", () => {
  const lines = wrapText("one two three four five six seven eight nine ten", 120, 20);
  assert.ok(lines.length > 1);
  assert.equal(lines.join(" "), "one two three four five six seven eight nine ten");
  const cut = wrapText("one two three four five six seven eight nine ten", 120, 20, 2);
  assert.equal(cut.length, 2);
  assert.ok(cut[1].endsWith("…"));
  assert.equal(xml('a"b'), "a&quot;b");
});

test("the Markdown keeps blocks, sides, values and sources", () => {
  const md = infoMarkdown(infoShape(ITEMS), (item) => (item.asset_id ? "report.pdf" : ""));
  assert.ok(md.startsWith("# Sales grew fast\n"));
  assert.ok(md.includes("## Rates"));
  assert.ok(md.includes("- **18%**: Revenue grew 18% _(report.pdf)_"));
  assert.ok(md.includes("**Before**") && md.includes("**After**"));
  assert.ok(md.includes("> **Key takeaway:** Online drove growth"));
});
