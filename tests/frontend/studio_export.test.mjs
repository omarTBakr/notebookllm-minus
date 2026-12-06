// Reports and data tables: their shape and their exports.
//
//     node --test tests/frontend/*.test.mjs

import test from "node:test";
import assert from "node:assert/strict";

import {
  csvField,
  deckMarkdown,
  deckShape,
  isRtl,
  mirror,
  reportMarkdown,
  reportShape,
  tableCsv,
  tableShape,
  takeawayCards,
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

// --- slide decks ---

const bullet = (n, slide) => ({ bullet: `B${n}`, chunk_order: n, asset_id: "a", ...(slide ? { slide } : {}) });

test("a finished deck reads title, subtitle, topic slides in order, then takeaways", () => {
  const items = [
    { ...bullet(1, "Intro"), deck_title: "Deck", deck_subtitle: "Sub", deck_takeaways: ["K1", " ", "K2"] },
    bullet(2, "Intro"),
    bullet(3, "Results"),
  ];
  const deck = deckShape(items, "More");

  assert.equal(deck.title, "Deck");
  assert.equal(deck.subtitle, "Sub");
  assert.deepEqual(deck.slides.map((s) => [s.title, s.items.length]), [["Intro", 2], ["Results", 1]]);
  assert.deepEqual(deck.takeaways, ["K1", "K2"]);
});

test("a deck still generating is shown five bullets to a slide", () => {
  const deck = deckShape([1, 2, 3, 4, 5, 6, 7].map((n) => bullet(n)), "More");

  assert.equal(deck.title, "");
  assert.deepEqual(deck.slides.map((s) => [s.title, s.items.length]), [["More", 5], ["More (2)", 2]]);
  assert.deepEqual(deck.takeaways, []);
});

test("the deck as markdown has a heading per slide, cited bullets and the takeaways", () => {
  const items = [{ ...bullet(1, "Intro"), deck_title: "Deck", deck_takeaways: ["K1"] }, bullet(2, "Intro")];
  const md = deckMarkdown(items, () => "paper.pdf", { takeaways: "Key takeaways" });

  assert.equal(
    md,
    "# Deck\n\n## Intro\n\n- B1 [1]\n- B2 [2]\n\n## Key takeaways\n\n- K1\n\n---\n\n[1] paper.pdf\n[2] paper.pdf\n",
  );
});

test("a laid-out deck reads each slide's layout, kicker, stat and figure, and old decks are plain bullets", () => {
  const items = [
    { ...bullet(1, "Growth"), slide_info: { layout: "stat", kicker: "Context", stat_value: "18%", stat_label: "growth" } },
    bullet(2, "Growth"),
    { ...bullet(3, "Chart"), slide_info: { layout: "image", figure: { asset_id: "a", chunk_order: 9, caption: "Fig" } } },
    { ...bullet(4, "Chart (2)"), slide_info: { layout: "bullets", continued: true } },
    bullet(5, "Old"),
  ];
  const deck = deckShape(items, "More");

  assert.deepEqual(deck.slides.map((s) => [s.title, s.layout]), [
    ["Growth", "stat"],
    ["Chart", "image"],
    ["Chart (2)", "bullets"],
    ["Old", "bullets"],
  ]);
  assert.equal(deck.slides[0].statValue, "18%");
  assert.equal(deck.slides[0].kicker, "Context");
  assert.equal(deck.slides[1].figure.chunk_order, 9);
  assert.deepEqual(deck.agenda, [], "three topics (a continuation is not one) are too few for an agenda");
});

test("four or more topics get an agenda", () => {
  const deck = deckShape([1, 2, 3, 4].map((n) => bullet(n, `T${n}`)), "More");
  assert.deepEqual(deck.agenda, ["T1", "T2", "T3", "T4"]);
});

test("takeaway cards match the pptx grid and boxes mirror for Arabic", () => {
  const body = [6, 30, 88, 58];
  assert.equal(new Set(takeawayCards(3, body).map((c) => c[1])).size, 1);
  const four = takeawayCards(4, body);
  assert.equal(new Set(four.map((c) => c[1])).size, 2);
  assert.equal(new Set(four.map((c) => c[0].toFixed(3))).size, 2);
  assert.deepEqual(mirror([6, 10, 40, 20], true), [54, 10, 40, 20]);
  assert.deepEqual(mirror([6, 10, 40, 20], false), [6, 10, 40, 20]);
});

test("a deck in Arabic reads right to left", () => {
  assert.equal(isRtl([{ bullet: "ارتفعت المبيعات في الربع الثالث", deck_title: "مراجعة" }]), true);
  assert.equal(isRtl([{ bullet: "Sales rose in Q3" }]), false);
  assert.equal(isRtl([]), false);
});
