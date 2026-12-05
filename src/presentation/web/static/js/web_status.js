// What the "searching the web" line under an answer says, with no DOM and no imports.
//
// Separated for the reason citation_label.js is: the wording rules are the
// part worth testing, and a module that imports nothing loads under `node --test`.

/** The line for one `step` event of phase `web`, or a reloaded answer.
 *
 *  `t` is the translator, passed in so this stays import-free.
 *
 *  - searching: "Searching the web for “q”…", every query when there are several
 *  - done: "Searched the web · 3 pages"
 *  - done with nothing found: "Searched the web · nothing found"
 *  - failed: "Web search failed; answered from your sources"
 *  - reloaded (no event, only web citations): "Searched the web"
 */
export function webStatusText(event, t) {
  if (!event) return t("searchedWeb");
  if (event.status === "searching") {
    const queries = (event.queries ?? []).filter(Boolean).map((q) => `“${q}”`);
    return queries.length
      ? t("searchingWebFor").replace("{q}", queries.join(", "))
      : t("searchingWeb");
  }
  if (event.failed) return t("webSearchFailed");
  const pages = Number(event.pages ?? 0);
  if (!pages) return `${t("searchedWeb")} · ${t("webNothingFound")}`;
  const unit = pages === 1 ? t("webPage") : t("webPages");
  return `${t("searchedWeb")} · ${pages} ${unit}`;
}

/** Whether a stored answer was grounded in the web: any web citation. */
export function usedWeb(citations) {
  return (citations ?? []).some((cite) => cite?.kind === "web");
}
