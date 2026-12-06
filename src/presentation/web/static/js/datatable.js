// Right panel: the data table.
//
// Facts arrive batch by batch and show as a long table (subject, attribute,
// value) while the table is being built; once every batch is in, the final
// pass pivots them into one row per subject and one column per attribute.
// Every value opens the page it came from.

import { $ } from "./dom.js";
import { citable, cite, generate, resume } from "./artifacts.js";
import { download, fileName, hidePanel, showPanel } from "./studio_panel.js";
import { tableCsv, tableShape } from "./studio_export.js";
import { t } from "./i18n.js";
import { toast } from "./soon.js";
import { state } from "./state.js";

const KIND = "data_table";

let items = [];
let status = "";

export function bindDataTable() {
  document.querySelector(".studio-card--table")?.addEventListener("click", async () => {
    open();
    const existing = await resume(KIND, { onItems: setItems, onStatus: setStatus });
    if (!existing) generate(KIND, { onItems: setItems, onStatus: setStatus });
  });

  $("datatable-close")?.addEventListener("click", () => hidePanel("datatable", items.length > 0));

  $("datatable-again")?.addEventListener("click", () => {
    items = [];
    render();
    generate(KIND, { onItems: setItems, onStatus: setStatus });
  });

  $("datatable-download")?.addEventListener("click", () => {
    download(fileName(state.notebook?.title, "table", "csv"), tableCsv(shape()), "text/csv;charset=utf-8");
  });
}

/** Show an existing table when the notebook opens, without generating one. */
export async function repaintDataTable() {
  items = [];
  status = "";
  const set = await resume(KIND, { onItems: setItems, onStatus: setStatus });
  if (set && !$("datatable")?.hidden) render();
}

function open() {
  showPanel("datatable");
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

function shape() {
  return tableShape(items, { subject: t("tableSubject"), attribute: t("tableAttribute"), value: t("tableValue") });
}

function render() {
  const panel = $("datatable");
  if (!panel || panel.hidden) return;

  const body = $("datatable-body");
  const note = $("datatable-status");
  const counter = $("datatable-count");
  const table = shape();

  if (counter) counter.textContent = table.rows.length ? String(table.rows.length) : "";
  const save = $("datatable-download");
  if (save) save.hidden = !(items.length > 0 && status !== "generating");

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

  const element = document.createElement("table");
  element.className = "datatable__table";

  const head = element.createTHead().insertRow();
  for (const column of table.columns) {
    const cell = document.createElement("th");
    cell.scope = "col";
    cell.textContent = column;
    head.append(cell);
  }

  const rows = element.createTBody();
  for (const row of table.rows) {
    const tr = rows.insertRow();
    row.forEach((cell, at) => {
      const td = document.createElement(at === 0 && table.wide ? "th" : "td");
      if (at === 0 && table.wide) td.scope = "row";

      if (citable(cell) && cell.value) {
        const link = document.createElement("button");
        link.type = "button";
        link.className = "datatable__cite";
        link.title = t("openSource");
        link.textContent = cell.value;
        link.addEventListener("click", () => cite(cell).catch((e) => toast(e.message)));
        td.append(link);
      } else {
        td.textContent = cell.value ?? "";
      }
      tr.append(td);
    });
  }

  body.append(element);
}
