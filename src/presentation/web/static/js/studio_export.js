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

/** Bullets on one slide before it continues on the next; matches
 *  SlideDeckService.MAX_BULLETS. */
export const SLIDE_BULLETS = 5;

/** Topic slides needed before a deck gets an agenda page (AGENDA_MIN). */
export const AGENDA_MIN = 4;

/** A slide deck's items as slides: title, subtitle, topic slides, takeaways.
 *
 *  After the final pass each item names its `slide`, the first of each slide
 *  carries `slide_info` (layout, kicker, notes, stat, labels, figure) and the
 *  first of the deck carries its title, subtitle and takeaways. Before it
 *  (still generating, or the outline failed) the bullets are shown five to a
 *  slide under *other*. A deck from before layouts has no `slide_info`: plain
 *  bullets. Mirrors deck_shape in application/services/studio/slide_deck_pptx.py. */
export function deckShape(items, other = "") {
  const first = items[0] ?? {};
  const slides = [];
  const loose = [];

  for (const item of items) {
    const title = (item.slide ?? "").trim();
    if (!title) {
      loose.push(item);
      continue;
    }
    if (!slides.length || slides.at(-1).title !== title) {
      const info = item.slide_info ?? {};
      slides.push({
        title,
        items: [],
        layout: info.layout || "bullets",
        kicker: info.kicker || "",
        notes: info.notes || "",
        statValue: info.stat_value || "",
        statLabel: info.stat_label || "",
        leftLabel: info.left_label || "",
        rightLabel: info.right_label || "",
        figure: info.figure ?? null,
        continued: Boolean(info.continued),
      });
    }
    slides.at(-1).items.push(item);
  }

  for (let start = 0; start < loose.length; start += SLIDE_BULLETS) {
    const page = start / SLIDE_BULLETS + 1;
    slides.push({
      title: page === 1 ? other : `${other} (${page})`,
      items: loose.slice(start, start + SLIDE_BULLETS),
      layout: "bullets",
      kicker: "",
      notes: "",
      statValue: "",
      statLabel: "",
      leftLabel: "",
      rightLabel: "",
      figure: null,
      continued: page > 1,
    });
  }

  const topics = slides.filter((slide) => !slide.continued).map((slide) => slide.title);

  return {
    title: (first.deck_title ?? "").trim(),
    subtitle: (first.deck_subtitle ?? "").trim(),
    slides,
    agenda: topics.length >= AGENDA_MIN ? topics : [],
    takeaways: (first.deck_takeaways ?? []).filter((line) => line && line.trim()),
  };
}

const ARABIC = /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]/gu;
const LETTER = /\p{L}/gu;

/** Mostly Arabic letters: the deck reads right to left. Mirrors is_rtl. */
export function isRtl(items) {
  const first = items[0] ?? {};
  const text = [first.deck_title ?? "", ...items.map((item) => item.bullet ?? ""), ...(first.deck_takeaways ?? [])].join(" ");
  const letters = text.match(LETTER)?.length ?? 0;
  const arabic = text.match(ARABIC)?.length ?? 0;
  return letters > 0 && arabic * 2 > letters;
}

/** A box (x, y, w, h in percent) mirrored for a right-to-left deck. */
export function mirror([x, y, w, h], rtl) {
  return rtl ? [100 - x - w, y, w, h] : [x, y, w, h];
}

/** Boxes for *count* takeaway cards inside *body*: up to three to a row, four
 *  as two by two, a short last row centred. Mirrors takeaway_cards. */
export function takeawayCards(count, body) {
  if (!count) return [];
  const [x0, y0, w0, h0] = body;
  const columns = count === 4 ? 2 : Math.min(count, 3);
  const rows = Math.ceil(count / columns);
  const gap = 2;
  const width = (w0 - gap * (columns - 1)) / columns;
  const height = (h0 - gap * (rows - 1)) / rows;
  const cards = [];
  for (let i = 0; i < count; i++) {
    const row = Math.floor(i / columns);
    const col = i % columns;
    const inRow = Math.min(columns, count - row * columns);
    const offset = ((columns - inRow) * (width + gap)) / 2;
    cards.push([x0 + offset + col * (width + gap), y0 + row * (height + gap), width, height]);
  }
  return cards;
}

/** The deck as markdown: one `##` per slide, bullets cited as [n] notes. */
export function deckMarkdown(items, sourceName = () => "", labels = {}) {
  const { fallbackTitle = "Slide deck", other = "", takeaways: takeawaysTitle = "Key takeaways" } = labels;
  const { title, subtitle, slides, takeaways } = deckShape(items, other);
  const lines = [`# ${title || fallbackTitle}`, ""];
  const notes = [];

  if (subtitle) lines.push(subtitle, "");

  for (const slide of slides) {
    lines.push(`## ${slide.title}`, "");
    if (slide.kicker) lines.push(`_${slide.kicker}_`, "");
    if (slide.statValue) lines.push(`**${slide.statValue}** ${slide.statLabel}`, "");
    for (const item of slide.items) {
      notes.push(sourceName(item));
      lines.push(`- ${item.bullet} [${notes.length}]`);
    }
    lines.push("");
  }

  if (takeaways.length) {
    lines.push(`## ${takeawaysTitle}`, "");
    for (const line of takeaways) lines.push(`- ${line}`);
    lines.push("");
  }

  if (notes.some(Boolean)) {
    lines.push("---", "");
    notes.forEach((note, at) => lines.push(`[${at + 1}] ${note}`));
    lines.push("");
  }

  return lines.join("\n").trimEnd() + "\n";
}
