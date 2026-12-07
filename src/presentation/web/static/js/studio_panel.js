// What the report and data-table panels share: one panel up at a time, and
// handing the reader a file.

import { $ } from "./dom.js";
import { takeOverPanel } from "./artifacts.js";

/** Every Studio panel that takes over the column. Opening one hides the rest. */
export const ARTIFACT_PANELS = ["flashcards", "quiz", "mindmap", "report", "datatable", "slides", "infographic"];

export function showPanel(id) {
  for (const other of ARTIFACT_PANELS) {
    const el = $(other);
    if (el) el.hidden = other !== id;
  }
  const empty = $("studio-empty");
  if (empty) empty.hidden = true;
  takeOverPanel(true);
}

export function hidePanel(id, hasContent) {
  const panel = $(id);
  if (panel) panel.hidden = true;
  takeOverPanel(false);
  const empty = $("studio-empty");
  if (empty) empty.hidden = hasContent;
}

/** Save *text* (or a Blob) as a file named *name*: a Blob link, clicked and revoked. */
export function download(name, text, type) {
  const url = URL.createObjectURL(text instanceof Blob ? text : new Blob([text], { type }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** A file name from a notebook title: no path characters, never empty. */
export function fileName(title, fallback, extension) {
  const base = (title || "").replace(/[\\/:*?"<>|\u0000-\u001f]+/g, " ").trim().slice(0, 80) || fallback;
  return `${base}.${extension}`;
}
