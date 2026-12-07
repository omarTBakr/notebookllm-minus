// The infographic poster, drawn as one SVG string.
//
// Pure functions, so node tests run them: no DOM, no fetch. The app puts the
// string in the page, and the same string (with the fonts embedded) is the SVG
// download and what the PNG is painted from, so the screen and the files are
// one picture.
//
// The poster is 1080 units wide and as tall as its blocks: a header, then one
// card per block (stats, chart, timeline, steps, compare, points), then the
// takeaway and the sources. Colours are the slide deck's themes
// (slide_theme.py). An Arabic poster mirrors every x position and sets
// direction="rtl", so "start" is the right-hand edge.
//
// Every fact is a <g data-n="..."> carrying its item's index: a click on it
// opens the page the fact came from.

export const WIDTH = 1080;
const PAD = 64;
const CARD_PAD = 36;
const INNER = WIDTH - 2 * PAD - 2 * CARD_PAD;
const GAP = 28;
const FONT = "'IBM Plex Sans Arabic', 'IBM Plex Sans', system-ui, sans-serif";

/** Escape text for SVG markup. */
export function xml(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/** Estimated width of *text* at *size*: no layout engine here, so by character. */
export function textWidth(text, size) {
  let units = 0;
  for (const ch of String(text)) {
    if (/[؀-ۿ]/.test(ch)) units += 0.5;
    else if (/[A-Z0-9%$€£]/.test(ch)) units += 0.64;
    else if (/[ il.,:;'|!]/.test(ch)) units += 0.3;
    else units += 0.54;
  }
  return units * size;
}

/** Lines of *text* that fit *width* at *size*; past *maxLines* the last ends in "…". */
export function wrapText(text, width, size, maxLines = Infinity) {
  const words = String(text ?? "").split(/\s+/).filter(Boolean);
  const lines = [];
  let line = "";
  for (const word of words) {
    const next = line ? `${line} ${word}` : word;
    if (line && textWidth(next, size) > width) {
      lines.push(line);
      line = word;
    } else {
      line = next;
    }
  }
  if (line) lines.push(line);
  if (lines.length > maxLines) {
    const kept = lines.slice(0, maxLines);
    kept[maxLines - 1] = `${kept[maxLines - 1].replace(/\s*\S*$/, "")}…`;
    return kept;
  }
  return lines;
}

/**
 * The poster's parts from the stored items: header, blocks in order (each
 * with its facts and their indexes), takeaway. Items with no block -- a set
 * still being written, or one whose layout failed -- become one list.
 */
export function infoShape(items, other = "") {
  const list = items ?? [];
  const first = list[0] ?? {};
  const header = {
    title: first.info_title ?? "",
    subtitle: first.info_subtitle ?? "",
    takeaway: first.info_takeaway ?? "",
    language: first.info_language ?? "",
  };
  const facts = list.map((item, n) => ({ item, n }));

  if (!Array.isArray(first.info_blocks)) {
    return { ...header, laidOut: false, blocks: facts.length ? [{ type: "points", heading: other, facts }] : [] };
  }

  const blocks = first.info_blocks.map((block) => ({ ...block, facts: [] }));
  for (const fact of facts) {
    const at = fact.item.block;
    if (Number.isInteger(at) && blocks[at]) blocks[at].facts.push(fact);
  }
  return { ...header, laidOut: true, blocks: blocks.filter((block) => block.facts.length) };
}

/** Whether a poster is right to left: its stored language, else its text. */
export function posterRtl(shape) {
  if (shape.language) return shape.language === "ar";
  const sample = [shape.title, ...shape.blocks.flatMap((b) => b.facts.map((f) => f.item.text))].join(" ");
  return (sample.match(/[؀-ۿ]/g) ?? []).length > sample.length / 4;
}

/**
 * The poster as an SVG string, and its height.
 *
 * *theme* is one of the design's themes (bg, surface, text, muted, accent,
 * accent2). *options*: rtl, labels ({takeaway, sources}), sources (names),
 * fallbackTitle, and fontCss (@font-face rules to embed, for the downloads).
 */
export function posterSvg(shape, theme, options = {}) {
  const rtl = options.rtl ?? posterRtl(shape);
  const labels = options.labels ?? {};
  const ctx = { rtl, theme };
  const parts = [];
  let y = PAD;

  // Header: an accent bar, the title, the subtitle.
  const title = shape.title || options.fallbackTitle || "";
  parts.push(rect(ctx, PAD, y, 96, 8, theme.accent, 4));
  y += 40;
  for (const line of wrapText(title, WIDTH - 2 * PAD, 56, 3)) {
    y += 62;
    parts.push(text(ctx, PAD, y, line, { size: 56, weight: 700, fill: theme.text }));
  }
  if (shape.subtitle) {
    y += 14;
    for (const line of wrapText(shape.subtitle, WIDTH - 2 * PAD, 26, 3)) {
      y += 36;
      parts.push(text(ctx, PAD, y, line, { size: 26, fill: theme.muted }));
    }
  }
  y += 44;

  shape.blocks.forEach((block, index) => {
    const [markup, height] = drawCard(ctx, block, index, y);
    parts.push(markup);
    y += height + GAP;
  });

  if (shape.takeaway) {
    const lines = wrapText(shape.takeaway, WIDTH - 2 * PAD - 2 * CARD_PAD, 32, 4);
    const height = CARD_PAD * 2 + 30 + lines.length * 44;
    parts.push(
      `<rect x="${PAD}" y="${y}" width="${WIDTH - 2 * PAD}" height="${height}" rx="24" fill="url(#info-band)"/>`,
    );
    let ty = y + CARD_PAD + 18;
    parts.push(
      text(ctx, PAD + CARD_PAD, ty, (labels.takeaway ?? "Key takeaway").toUpperCase(), {
        size: 18,
        weight: 700,
        fill: theme.bg,
        spacing: 2,
      }),
    );
    for (const line of lines) {
      ty += 44;
      parts.push(text(ctx, PAD + CARD_PAD, ty, line, { size: 32, weight: 600, fill: theme.bg }));
    }
    y += height + GAP;
  }

  const sources = (options.sources ?? []).filter(Boolean);
  if (sources.length) {
    const line = `${labels.sources ?? "Sources"}: ${sources.join(" · ")}`;
    for (const each of wrapText(line, WIDTH - 2 * PAD, 18, 3)) {
      y += 26;
      parts.push(text(ctx, PAD, y, each, { size: 18, fill: theme.muted }));
    }
    y += 10;
  }
  const height = Math.ceil(y + PAD - GAP / 2);

  const style = options.fontCss ? `<style>${options.fontCss}</style>` : "";
  const svg = [
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${WIDTH} ${height}" width="${WIDTH}" height="${height}"`,
    ` direction="${rtl ? "rtl" : "ltr"}" font-family="${FONT}">`,
    `<defs>${style}`,
    `<linearGradient id="info-band" x1="0" y1="0" x2="1" y2="1">`,
    `<stop offset="0" stop-color="${theme.accent}"/><stop offset="1" stop-color="${theme.accent2}"/></linearGradient>`,
    `</defs>`,
    `<rect width="${WIDTH}" height="${height}" fill="${theme.bg}"/>`,
    `<circle cx="${mirrorX(ctx, WIDTH - 90)}" cy="70" r="230" fill="${theme.accent}" opacity="0.16"/>`,
    `<circle cx="${mirrorX(ctx, WIDTH - 250)}" cy="-30" r="150" fill="${theme.accent2}" opacity="0.14"/>`,
    ...parts,
    `</svg>`,
  ].join("");
  return { svg, height };
}

// --- one card per block ---------------------------------------------------------------

const DRAW = { stats: drawStats, chart: drawChart, timeline: drawTimeline, steps: drawSteps, compare: drawCompare };

function drawCard(ctx, block, index, top) {
  const { theme } = ctx;
  const x = PAD + CARD_PAD;
  let y = top + CARD_PAD;
  const head = [];
  if (block.heading) {
    head.push(
      `<circle cx="${mirrorX(ctx, x + 18)}" cy="${y + 16}" r="18" fill="${theme.accent}"/>`,
      text(ctx, x + 18, y + 24, String(index + 1), { size: 20, weight: 700, fill: theme.bg, anchor: "middle" }),
      text(ctx, x + 50, y + 26, block.heading, { size: 30, weight: 700, fill: theme.text }),
    );
    y += 60;
  }
  const [body, height] = (DRAW[block.type] ?? drawPoints)(ctx, block, x, y);
  const total = y - top + height + CARD_PAD;
  const card = rect(ctx, PAD, top, WIDTH - 2 * PAD, total, theme.surface, 24, 0.9);
  return [card + head.join("") + body, total];
}

function fact(ctx, n, inner) {
  return `<g class="info-fact" data-n="${n}">${inner}</g>`;
}

function drawStats(ctx, block, x, y) {
  const { theme } = ctx;
  const count = block.facts.length;
  const columns = count === 4 ? 2 : Math.min(count, 3);
  const gap = 20;
  const width = (INNER - gap * (columns - 1)) / columns;
  const parts = [];
  let rowHeight = 0;
  let height = 0;
  block.facts.forEach(({ item, n }, i) => {
    const column = i % columns;
    if (column === 0 && i) {
      height += rowHeight + gap;
      rowHeight = 0;
    }
    const tx = x + column * (width + gap);
    const ty = y + height;
    const valueSize = Math.min(64, (width - 32) / Math.max(1, textWidth(item.value || "", 1)));
    const label = wrapText(item.label || item.text, width - 32, 20, 3);
    const tile = 28 + valueSize + 12 + label.length * 28 + 20;
    rowHeight = Math.max(rowHeight, tile);
    const inner = [
      rect(ctx, tx, ty, width, tile, theme.bg, 18, 0.55),
      text(ctx, tx + 16, ty + 22 + valueSize, item.value || "", { size: valueSize, weight: 700, fill: theme.accent }),
      ...label.map((line, k) =>
        text(ctx, tx + 16, ty + 34 + valueSize + 24 + k * 28, line, { size: 20, fill: theme.muted }),
      ),
    ];
    parts.push(fact(ctx, n, inner.join("")));
  });
  return [parts.join(""), height + rowHeight];
}

function drawChart(ctx, block, x, y) {
  const { theme } = ctx;
  const values = block.facts.map(({ item }) => Number(item.number) || 0);
  const max = Math.max(...values, 0) || 1;
  const labelWidth = 340;
  const valueWidth = 130;
  const track = INNER - labelWidth - valueWidth - 24;
  const parts = [];
  let height = 0;
  block.facts.forEach(({ item, n }, i) => {
    const lines = wrapText(item.label || item.text, labelWidth, 20, 2);
    const row = Math.max(48, lines.length * 26 + 16);
    const bar = Math.max(6, (values[i] / max) * track);
    const top = y + height;
    const inner = [
      ...lines.map((line, k) =>
        text(ctx, x, top + 22 + k * 26 + (row - 16 - lines.length * 26) / 2, line, { size: 20, fill: theme.text }),
      ),
      rect(ctx, x + labelWidth + 12, top + row / 2 - 14, track, 28, theme.bg, 14, 0.6),
      rect(ctx, x + labelWidth + 12, top + row / 2 - 14, bar, 28, values[i] === max ? theme.accent2 : theme.accent, 14),
      text(ctx, x + labelWidth + 24 + track, top + row / 2 + 8, item.value || String(values[i]), {
        size: 22,
        weight: 700,
        fill: theme.text,
      }),
    ];
    parts.push(`<g class="info-fact" data-n="${n}" data-bar="${bar.toFixed(1)}">${inner.join("")}</g>`);
    height += row + 10;
  });
  return [parts.join(""), height - 10];
}

function drawTimeline(ctx, block, x, y) {
  const { theme } = ctx;
  const yearWidth = 150;
  const lineX = x + yearWidth + 20;
  const parts = [];
  let height = 0;
  const rows = block.facts.map(({ item, n }) => {
    const lines = wrapText(item.text, INNER - yearWidth - 70, 22, 3);
    return { item, n, lines, row: Math.max(56, lines.length * 30 + 22) };
  });
  const total = rows.reduce((sum, r) => sum + r.row, 0);
  parts.push(rect(ctx, lineX - 2, y + 10, 4, Math.max(0, total - 30), theme.accent, 2, 0.5));
  for (const { item, n, lines, row } of rows) {
    const top = y + height;
    const inner = [
      text(ctx, x, top + 30, item.date || "", { size: 26, weight: 700, fill: theme.accent }),
      `<circle cx="${mirrorX(ctx, lineX)}" cy="${top + 22}" r="11" fill="${theme.accent2}" stroke="${theme.surface}" stroke-width="4"/>`,
      ...lines.map((line, k) => text(ctx, lineX + 30, top + 30 + k * 30, line, { size: 22, fill: theme.text })),
    ];
    parts.push(fact(ctx, n, inner.join("")));
    height += row;
  }
  return [parts.join(""), height - 20];
}

function drawSteps(ctx, block, x, y) {
  const { theme } = ctx;
  const parts = [];
  let height = 0;
  block.facts.forEach(({ item, n }, i) => {
    const lines = wrapText(item.text, INNER - 90, 22, 3);
    const row = Math.max(64, lines.length * 30 + 30);
    const top = y + height;
    const inner = [];
    if (i < block.facts.length - 1) {
      inner.push(rect(ctx, x + 26, top + 52, 4, row - 40, theme.accent2, 2, 0.6));
    }
    inner.push(
      `<circle cx="${mirrorX(ctx, x + 28)}" cy="${top + 28}" r="26" fill="${theme.accent}"/>`,
      text(ctx, x + 28, top + 37, String(i + 1), { size: 24, weight: 700, fill: theme.bg, anchor: "middle" }),
      ...lines.map((line, k) => text(ctx, x + 78, top + 36 + k * 30, line, { size: 22, fill: theme.text })),
    );
    parts.push(fact(ctx, n, inner.join("")));
    height += row;
  });
  return [parts.join(""), height - 10];
}

function drawCompare(ctx, block, x, y) {
  const { theme } = ctx;
  const gap = 24;
  const width = (INNER - gap) / 2;
  const parts = [];
  let tallest = 0;
  ["left", "right"].forEach((side, column) => {
    const cx = x + column * (width + gap);
    const colour = column ? theme.accent2 : theme.accent;
    const label = column ? block.right_label : block.left_label;
    let height = 0;
    parts.push(rect(ctx, cx, y, width, 6, colour, 3));
    height += 20;
    for (const line of wrapText(label || "", width, 24, 2)) {
      height += 30;
      parts.push(text(ctx, cx, y + height, line, { size: 24, weight: 700, fill: colour }));
    }
    height += 14;
    for (const { item, n } of block.facts.filter((f) => f.item.side === side)) {
      const lines = wrapText(item.text, width - 24, 21, 4);
      const inner = [
        `<circle cx="${mirrorX(ctx, cx + 6)}" cy="${y + height + 21}" r="5" fill="${colour}"/>`,
        ...lines.map((line, k) =>
          text(ctx, cx + 22, y + height + 28 + k * 29, line, { size: 21, fill: theme.text }),
        ),
      ];
      parts.push(fact(ctx, n, inner.join("")));
      height += lines.length * 29 + 18;
    }
    tallest = Math.max(tallest, height);
  });
  return [parts.join(""), tallest];
}

function drawPoints(ctx, block, x, y) {
  const { theme } = ctx;
  const parts = [];
  let height = 0;
  for (const { item, n } of block.facts) {
    const lines = wrapText(item.text, INNER - 34, 22, 4);
    const inner = [
      rect(ctx, x, y + height + 12, 12, 12, theme.accent, 3),
      ...lines.map((line, k) => text(ctx, x + 30, y + height + 24 + k * 30, line, { size: 22, fill: theme.text })),
    ];
    parts.push(fact(ctx, n, inner.join("")));
    height += lines.length * 30 + 16;
  }
  return [parts.join(""), Math.max(0, height - 16)];
}

// --- primitives, mirrored for a right-to-left poster -------------------------------------

function mirrorX(ctx, x) {
  return ctx.rtl ? WIDTH - x : x;
}

function rect(ctx, x, y, width, height, fill, radius = 0, opacity = 1) {
  const left = ctx.rtl ? WIDTH - x - width : x;
  const alpha = opacity < 1 ? ` opacity="${opacity}"` : "";
  return `<rect x="${round(left)}" y="${round(y)}" width="${round(width)}" height="${round(height)}" rx="${radius}" fill="${fill}"${alpha}/>`;
}

function text(ctx, x, y, content, { size, weight = 400, fill, anchor = "start", spacing = 0 }) {
  const extra = spacing ? ` letter-spacing="${spacing}"` : "";
  return (
    `<text x="${round(mirrorX(ctx, x))}" y="${round(y)}" font-size="${round(size)}" font-weight="${weight}"` +
    ` fill="${fill}" text-anchor="${anchor}"${extra}>${xml(content)}</text>`
  );
}

function round(value) {
  return Math.round(value * 10) / 10;
}

/** The poster as Markdown: title, each block's heading and facts, the takeaway. */
export function infoMarkdown(shape, sourceName = () => "", labels = {}) {
  const lines = [`# ${shape.title || labels.fallbackTitle || "Infographic"}`, ""];
  if (shape.subtitle) lines.push(`_${shape.subtitle}_`, "");
  for (const block of shape.blocks) {
    if (block.heading) lines.push(`## ${block.heading}`, "");
    const sides = block.type === "compare" ? ["left", "right"] : [null];
    for (const side of sides) {
      if (side) lines.push(`**${side === "left" ? block.left_label : block.right_label}**`, "");
      for (const { item } of block.facts.filter((f) => !side || f.item.side === side)) {
        const lead = block.type === "timeline" && item.date ? `**${item.date}**: ` : "";
        const value = ["stats", "chart"].includes(block.type) && item.value ? `**${item.value}**: ` : "";
        const source = sourceName(item);
        lines.push(`- ${lead}${value}${item.text}${source ? ` _(${source})_` : ""}`);
      }
      lines.push("");
    }
  }
  if (shape.takeaway) lines.push(`> **${labels.takeaway ?? "Key takeaway"}:** ${shape.takeaway}`, "");
  return lines.join("\n").trimEnd() + "\n";
}
