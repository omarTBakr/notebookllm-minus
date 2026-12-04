// How a report and a data table are shaped and exported, with no DOM and no imports.
//
// Separated like artifact_items.js, so the rules can be tested under
// `node --test` without a browser.

/** A report's items as a document: title, summary and sections in order.
 *
 *  Before the final pass the items carry no section: each finding is then its
 *  own entry under one untitled section, in the order they arrived. */
export function reportShape(items) {
  const first = items[0] ?? {};
  const sections = [];
  const byHeading = new Map();

  for (const item of items) {
    const heading = item.section ?? "";
    if (!byHeading.has(heading)) {
      const section = { heading, items: [] };
      byHeading.set(heading, section);
      sections.push(section);
    }
    byHeading.get(heading).items.push(item);
  }

  return {
    title: first.report_title ?? "",
    summary: first.report_summary ?? "",
    sections,
  };
}

/** The report as markdown, for copying or saving. Citations become [n] notes
 *  naming the source and, when known, its page. */
export function reportMarkdown(items, sourceName = () => "", fallbackTitle = "Report") {
  const { title, summary, sections } = reportShape(items);
  const lines = [`# ${title || fallbackTitle}`, ""];
  const notes = [];

  if (summary) lines.push(summary, "");

  for (const section of sections) {
    if (section.heading) lines.push(`## ${section.heading}`, "");
    for (const item of section.items) {
      notes.push(sourceName(item));
      lines.push(`**${item.heading}.** ${item.text} [${notes.length}]`, "");
    }
  }

  if (notes.some(Boolean)) {
    lines.push("---", "");
    notes.forEach((note, at) => lines.push(`[${at + 1}] ${note}`));
    lines.push("");
  }

  return lines.join("\n").trimEnd() + "\n";
}

/** A data table's items as rows and columns.
 *
 *  After the final pass each item is a row with `cells` and the first names
 *  the `columns`. Before it, items are single facts and the table is long:
 *  subject, attribute, value. Each cell keeps what it needs to be cited. */
export function tableShape(items, labels = { subject: "Subject", attribute: "Attribute", value: "Value" }) {
  const wide = items.length > 0 && Array.isArray(items[0].columns);

  if (wide) {
    const columns = items[0].columns;
    return {
      wide: true,
      columns: [labels.subject, ...columns],
      rows: items.map((row) => [
        { value: row.subject, asset_id: row.asset_id, chunk_order: row.chunk_order },
        ...columns.map((column) => row.cells?.[column] ?? { value: "" }),
      ]),
    };
  }

  return {
    wide: false,
    columns: [labels.subject, labels.attribute, labels.value],
    rows: items.map((fact) => [
      { value: fact.subject },
      { value: fact.attribute },
      { value: fact.value, asset_id: fact.asset_id, chunk_order: fact.chunk_order },
    ]),
  };
}

/** One CSV field: quoted when it has to be, with quotes doubled (RFC 4180).
 *  A leading =, +, - or @ is prefixed with ' so a spreadsheet does not run it
 *  as a formula: the values came from a document, not from the reader. */
export function csvField(value) {
  let text = String(value ?? "");
  if (/^[=+\-@]/.test(text)) text = `'${text}`;
  return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

/** The table as CSV text, header first, CRLF line ends. */
export function tableCsv(shape) {
  const lines = [shape.columns.map(csvField).join(",")];
  for (const row of shape.rows) lines.push(row.map((cell) => csvField(cell.value)).join(","));
  return lines.join("\r\n") + "\r\n";
}
