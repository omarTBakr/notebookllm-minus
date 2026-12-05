import assert from "node:assert/strict";
import test from "node:test";

import { usedWeb, webStatusText } from "../../src/presentation/web/static/js/web_status.js";

const strings = {
  searchingWeb: "Searching the web…",
  searchingWebFor: "Searching the web for {q}…",
  searchedWeb: "Searched the web",
  webNothingFound: "nothing found",
  webSearchFailed: "Web search failed; answered from your sources",
  webPage: "page",
  webPages: "pages",
};
const t = (key) => strings[key] ?? key;

test("searching names the query, or every query", () => {
  assert.equal(
    webStatusText({ status: "searching", queries: ["tram app news"] }, t),
    "Searching the web for “tram app news”…",
  );
  assert.equal(
    webStatusText({ status: "searching", queries: ["a", "b"] }, t),
    "Searching the web for “a”, “b”…",
  );
  assert.equal(webStatusText({ status: "searching", queries: [] }, t), "Searching the web…");
});

test("done counts the pages, in the singular for one", () => {
  assert.equal(webStatusText({ status: "done", pages: 3, failed: false }, t), "Searched the web · 3 pages");
  assert.equal(webStatusText({ status: "done", pages: 1, failed: false }, t), "Searched the web · 1 page");
  assert.equal(webStatusText({ status: "done", pages: 0, failed: false }, t), "Searched the web · nothing found");
});

test("a failed search says the answer comes from the sources", () => {
  assert.equal(webStatusText({ status: "done", pages: 0, failed: true }, t), strings.webSearchFailed);
});

test("a reloaded answer with web citations just says it searched", () => {
  assert.equal(webStatusText(null, t), "Searched the web");
  assert.equal(usedWeb([{ kind: "text" }, { kind: "web", url: "https://a.example/" }]), true);
  assert.equal(usedWeb([{ kind: "text" }]), false);
  assert.equal(usedWeb(undefined), false);
});
