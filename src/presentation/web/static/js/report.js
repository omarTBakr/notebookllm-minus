// Right panel: the briefing report.
//
// Findings arrive batch by batch and show as a list while the report is being
// written; once every batch is in, the final pass gives it a title, a summary
// and sections. Each finding opens the page it came from.

import { $ } from "./dom.js";
import { citable, cite, generate, resume } from "./artifacts.js";
import { download, fileName, hidePanel, showPanel } from "./studio_panel.js";
import { reportMarkdown, reportShape } from "./studio_export.js";
import { t } from "./i18n.js";
import { toast } from "./soon.js";
import { state } from "./state.js";

const KIND = "report";

let items = [];
let status = "";

export function bindReport() {
  document.querySelector(".studio-card--report")?.addEventListener("click", async () => {
    open();
    const existing = await resume(KIND, { onItems: setItems, onStatus: setStatus });
    if (!existing) generate(KIND, { onItems: setItems, onStatus: setStatus });
  });

  $("report-close")?.addEventListener("click", () => hidePanel("report", items.length > 0));

  $("report-again")?.addEventListener("click", () => {
    items = [];
    render();
    generate(KIND, { onItems: setItems, onStatus: setStatus });
  });

  $("report-copy")?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(markdown());
      toast(t("copied"));
    } catch (error) {
      toast(error.message);
    }
  });

  $("report-download")?.addEventListener("click", () => {
    download(fileName(state.notebook?.title, "report", "md"), markdown(), "text/markdown;charset=utf-8");
  });
}

/** Show an existing report when the notebook opens, without generating one. */
export async function repaintReport() {
  items = [];
  status = "";
  const set = await resume(KIND, { onItems: setItems, onStatus: setStatus });
  if (set && !$("report")?.hidden) render();
}

function open() {
  showPanel("report");
  render();
}

function setItems(next) {
  items = next;
  render();
}

function setStatus(next) {
  status = next;
  render();
}

function sourceName(item) {
  const source = state.sources?.find((s) => s.asset_id === item.asset_id);
  return source?.name ?? "";
}

function markdown() {
  return reportMarkdown(items, sourceName, state.notebook?.title || t("reports"));
}

function render() {
  const panel = $("report");
  if (!panel || panel.hidden) return;

  const body = $("report-body");
  const note = $("report-status");
  const counter = $("report-count");
  const exportable = items.length > 0 && status !== "generating";

  if (counter) counter.textContent = items.length ? String(items.length) : "";
  for (const id of ["report-copy", "report-download"]) {
    const button = $(id);
    if (button) button.hidden = !exportable;
  }

  if (note) {
    note.textContent = status === "generating" ? (items.length ? t("studioStillAdding") : t("studioWorking")) : "";
    note.classList.toggle("busy", status === "generating");
    note.hidden = !note.textContent;
  }

  if (!body) return;
  body.replaceChildren();

  if (!items.length) {
    body.textContent = status === "generating" ? "" : t("studioNothingYet");
    return;
  }

  const { title, summary, sections } = reportShape(items);

  if (title) {
    const heading = document.createElement("h4");
    heading.className = "report__title";
    heading.textContent = title;
    body.append(heading);
  }

  if (summary) {
    const lead = document.createElement("p");
    lead.className = "report__summary";
    lead.textContent = summary;
    body.append(lead);
  }

  for (const section of sections) {
    if (section.heading) {
      const heading = document.createElement("h5");
      heading.className = "report__section";
      heading.textContent = section.heading;
      body.append(heading);
    }

    for (const item of section.items) {
      const block = document.createElement("div");
      block.className = "report__point";

      const name = document.createElement("strong");
      name.textContent = `${item.heading}. `;

      const text = document.createElement("span");
      text.textContent = item.text;

      block.append(name, text);

      if (citable(item)) {
        const link = document.createElement("button");
        link.type = "button";
        link.className = "report__cite";
        link.textContent = sourceName(item) || t("openSource");
        link.title = t("openSource");
        link.addEventListener("click", () => cite(item).catch((e) => toast(e.message)));
        block.append(" ", link);
      }

      body.append(block);
    }
  }
}
