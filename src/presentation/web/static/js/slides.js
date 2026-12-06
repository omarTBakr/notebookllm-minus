// Right panel: the slide deck, drawn as real slides.
//
// Each page is a 16:9 slide drawn from the design the .pptx is drawn from
// (GET /studio/slide_deck/themes, defined once in slide_theme.py): the same
// theme colours and background art, every box at the same place, type sized
// in points of a 960-point page. The slide sits in a size container and every
// length is in `cqw`, so the narrow Studio column, a thumbnail and full screen
// all show the same slide at different sizes.
//
// Pages: a cover, an agenda for longer decks, one page per topic slide in its
// layout (bullets, stat, image, compare, quote), then the takeaways. Bullets
// arrive batch by batch and are shown five to a slide while the deck is being
// written; once every batch is in, the final pass lays them out. Each bullet
// keeps a small chip that opens the page it came from, hidden while presenting.

import { $ } from "./dom.js";
import { api } from "./api.js";
import { citable, cite, generate, resume } from "./artifacts.js";
import { download, hidePanel, showPanel } from "./studio_panel.js";
import { deckMarkdown, deckShape, isRtl, mirror, takeawayCards } from "./studio_export.js";
import { currentLang, t } from "./i18n.js";
import { toast } from "./soon.js";
import { state } from "./state.js";

const KIND = "slide_deck";
const THEME_KEY = "notebookllm.slideTheme";
const LANG_KEY = "notebookllm.slideLanguage";

let items = [];
let status = "";
let at = 0;
let design = null;
let designing = null;

export function bindSlides() {
  $("btn-slides")?.addEventListener("click", async () => {
    open();
    const existing = await resume(KIND, { onItems: setItems, onStatus: setStatus });
    if (!existing) askLanguage();
  });

  for (const button of document.querySelectorAll("[data-slide-lang]")) {
    button.addEventListener("click", () => {
      const language = button.dataset.slideLang;
      localStorage.setItem(LANG_KEY, language);
      choosing(false);
      generate(KIND, { onItems: setItems, onStatus: setStatus, language });
    });
  }

  $("slides-close")?.addEventListener("click", () => hidePanel("slides", items.length > 0));

  $("slides-again")?.addEventListener("click", askLanguage);

  $("slides-prev")?.addEventListener("click", () => go(-1));
  $("slides-next")?.addEventListener("click", () => go(1));

  // Arrow keys step through the deck while it has focus, and anywhere while
  // presenting. In a right-to-left deck "next" is to the left.
  $("slides-body")?.addEventListener("keydown", onKey);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && expanded()) {
      setExpanded(false);
      event.preventDefault();
      return;
    }
    // Keys pressed inside the deck are handled by its own listener; this one
    // catches the rest while the deck fills the screen.
    if ($("slides-body")?.contains(event.target)) return;
    if (document.fullscreenElement === $("slides-body") || expanded()) onKey(event);
  });

  $("slides-enlarge")?.addEventListener("click", () => setExpanded(true));

  $("slides-theme")?.addEventListener("change", (event) => {
    localStorage.setItem(THEME_KEY, event.target.value);
    render();
  });

  $("slides-present")?.addEventListener("click", async () => {
    try {
      await $("slides-body")?.requestFullscreen();
    } catch (error) {
      toast(error.message);
    }
  });
  document.addEventListener("fullscreenchange", () => {
    $("slides-body")?.classList.toggle("slides--presenting", document.fullscreenElement === $("slides-body"));
  });
  // A click on the small slide enlarges it; enlarged or presenting, a click
  // on the slide moves on and a click beside it closes the enlarged view.
  $("slides-body")?.addEventListener("click", (event) => {
    if (event.target.closest("button") || !items.length) return;
    const onSlide = event.target.closest(".slide-frame");
    if (document.fullscreenElement === $("slides-body")) go(1);
    else if (expanded()) onSlide ? go(1) : setExpanded(false);
    else if (onSlide) setExpanded(true);
  });

  $("slides-copy")?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(markdown());
      toast(t("copied"));
    } catch (error) {
      toast(error.message);
    }
  });

  $("slides-pptx")?.addEventListener("click", async () => {
    try {
      const { name, blob } = await api.downloadSlideDeck(state.notebook?.chat_id, themeId());
      download(name, blob);
    } catch (error) {
      toast(error.message);
    }
  });
}

/** Show an existing deck when the notebook opens, without generating one. */
export async function repaintSlides() {
  items = [];
  status = "";
  at = 0;
  const set = await resume(KIND, { onItems: setItems, onStatus: setStatus });
  if (set && !$("slides")?.hidden) render();
}

/** Ask which language the next deck is written in; the last choice (or the
 * interface's language) is the one already highlighted. */
function askLanguage() {
  items = [];
  at = 0;
  render();
  const last = localStorage.getItem(LANG_KEY) || currentLang();
  for (const button of document.querySelectorAll("[data-slide-lang]")) {
    button.classList.toggle("is-picked", button.dataset.slideLang === last);
  }
  choosing(true);
}

function choosing(on) {
  $("slides")?.classList.toggle("slides--choosing", on);
  const ask = $("slides-language");
  if (ask) ask.hidden = !on;
  if (on) ask?.querySelector(".is-picked")?.focus();
}

function open() {
  choosing(false);
  showPanel("slides");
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

function onKey(event) {
  const keys = ["ArrowLeft", "ArrowRight", " ", "PageDown", "PageUp"];
  if (!keys.includes(event.key)) return;
  const rtl = isRtl(items);
  let step = event.key === " " || event.key === "PageDown" ? 1 : event.key === "PageUp" ? -1 : 0;
  if (!step) step = (event.key === "ArrowRight") !== rtl ? 1 : -1;
  go(step);
  event.preventDefault();
}

function expanded() {
  return $("slides-body")?.classList.contains("slides--expanded") ?? false;
}

function setExpanded(on) {
  $("slides-body")?.classList.toggle("slides--expanded", on);
  render();
  $("slides-body")?.focus({ preventScroll: true });
}

function go(step) {
  at += step;
  render();
  if (!document.fullscreenElement) $("slides-body")?.focus({ preventScroll: true });
}

/** The design, fetched once per page load; render() runs again when it lands. */
function loadDesign() {
  if (design || designing || !state.notebook?.chat_id) return;
  designing = api
    .slideDesign(state.notebook.chat_id)
    .then((loaded) => {
      design = loaded;
      fillThemes();
      render();
    })
    .catch((error) => toast(error.message))
    .finally(() => {
      designing = null;
    });
}

function fillThemes() {
  const select = $("slides-theme");
  if (!select || !design) return;
  select.replaceChildren(
    ...design.themes.map((theme) => {
      const option = document.createElement("option");
      option.value = theme.id;
      option.textContent = theme.name;
      return option;
    }),
  );
  select.value = themeId();
}

function themeId() {
  const saved = localStorage.getItem(THEME_KEY);
  const known = design?.themes.some((theme) => theme.id === saved);
  return known ? saved : (design?.default ?? "");
}

function theme() {
  return design?.themes.find((each) => each.id === themeId()) ?? design?.themes[0];
}

function sourceName(item) {
  const source = state.sources?.find((s) => s.asset_id === item.asset_id);
  return source?.name ?? "";
}

function labels() {
  return design?.labels[isRtl(items) ? "rtl" : "ltr"] ?? {};
}

function markdown() {
  return deckMarkdown(items, sourceName, {
    fallbackTitle: state.notebook?.title || t("slideDeck"),
    other: labels().other || t("slidesMore"),
    takeaways: labels().takeaways || t("keyTakeaways"),
  });
}

/** Cover, agenda, topic slides, takeaways: the pages the reader steps through. */
function pages() {
  const words = labels();
  const deck = deckShape(items, words.other || t("slidesMore"));
  const sources = new Set(items.map((item) => item.asset_id).filter(Boolean));
  const list = [
    {
      kind: "cover",
      title: deck.title || state.notebook?.title || words.title || t("slideDeck"),
      subtitle: deck.subtitle,
      meta: sources.size ? (words.documents ?? "{n}").replace("{n}", sources.size) : "",
    },
  ];
  if (deck.agenda.length) list.push({ kind: "agenda", title: words.agenda, lines: deck.agenda });
  for (const slide of deck.slides) list.push({ kind: "topic", ...slide });
  if (deck.takeaways.length) list.push({ kind: "takeaways", title: words.takeaways, lines: deck.takeaways });
  return { list, deckTitle: deck.title || state.notebook?.title || "" };
}

function render() {
  const panel = $("slides");
  if (!panel || panel.hidden) return;
  loadDesign();

  const body = $("slides-body");
  const note = $("slides-status");
  const counter = $("slides-count");
  const thumbs = $("slides-thumbs");
  const exportable = items.length > 0 && status !== "generating";

  if (counter) counter.textContent = items.length ? String(items.length) : "";
  for (const id of ["slides-pptx", "slides-copy"]) {
    const button = $(id);
    if (button) button.hidden = !exportable;
  }
  const present = $("slides-present");
  if (present) present.hidden = !items.length || !document.fullscreenEnabled;
  const enlarge = $("slides-enlarge");
  if (enlarge) enlarge.hidden = !items.length;

  if (note) {
    note.textContent = status === "generating" ? (items.length ? t("studioStillAdding") : t("studioWorking")) : "";
    note.hidden = !note.textContent;
  }

  if (!body) return;
  body.tabIndex = 0;

  const position = $("slides-counter");
  const prev = $("slides-prev");
  const next = $("slides-next");

  if (!items.length || !design) {
    if (thumbs) thumbs.replaceChildren();
    // Nothing yet: a word unless it is still being written (the status line
    // says so) or the design is still on its way.
    body.textContent = !items.length && status !== "generating" ? t("studioNothingYet") : "";
    if (position) position.textContent = "";
    if (prev) prev.disabled = true;
    if (next) next.disabled = true;
    return;
  }

  const { list, deckTitle } = pages();
  at = Math.max(0, Math.min(at, list.length - 1));

  if (position) position.textContent = t("slideOf").replace("{n}", at + 1).replace("{total}", list.length);
  if (prev) prev.disabled = at === 0;
  if (next) next.disabled = at === list.length - 1;

  body.replaceChildren(drawPage(list[at], at + 1, deckTitle, true));
  if (expanded()) {
    const hint = document.createElement("p");
    hint.className = "slides__hint";
    hint.textContent = t("closeEnlarged");
    body.append(hint);
  }

  if (thumbs) {
    thumbs.replaceChildren(
      ...list.map((page, index) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "slides__thumb" + (index === at ? " is-current" : "");
        button.setAttribute("aria-label", t("slideOf").replace("{n}", index + 1).replace("{total}", list.length));
        button.append(drawPage(page, index + 1, deckTitle, false));
        button.addEventListener("click", () => {
          at = index;
          render();
        });
        return button;
      }),
    );
    thumbs.querySelector(".is-current")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
}

// --- drawing one page --------------------------------------------------------------

/** One page as a 16:9 frame. *live* adds citation chips and figure loading. */
function drawPage(page, number, deckTitle, live) {
  const look = theme();
  const rtl = isRtl(items);
  const geometry = design.geometry;
  const pt = design.font_pt;

  const frame = document.createElement("div");
  frame.className = "slide-frame";
  const slide = document.createElement("div");
  slide.className = `slide-page slide-page--${page.kind === "topic" ? page.layout : page.kind}`;
  slide.dir = rtl ? "rtl" : "ltr";
  slide.lang = rtl ? "ar" : "en";
  const art = page.kind === "cover" ? "cover" : page.kind === "takeaways" ? "section" : "content";
  slide.style.backgroundImage = `url("${look.art[art]}")`;
  for (const [name, value] of Object.entries({
    "--s-text": look.text,
    "--s-muted": look.muted,
    "--s-accent": look.accent,
    "--s-accent2": look.accent2,
    "--s-surface": look.surface,
    "--s-bg": look.bg,
  })) {
    slide.style.setProperty(name, value);
  }
  frame.append(slide);

  const place = (layout, part, className, size) => {
    const [x, y, w, h] = mirror(geometry[layout]?.[part] ?? geometry.header[part], rtl);
    const el = document.createElement("div");
    el.className = `s-box ${className}`;
    Object.assign(el.style, { left: `${x}%`, top: `${y}%`, width: `${w}%`, height: `${h}%` });
    if (size) el.style.fontSize = `calc(${pt[size]} * 100cqw / 960)`;
    slide.append(el);
    return el;
  };
  const text = (layout, part, className, size, value) => {
    const el = place(layout, part, className, size);
    el.textContent = value;
    return el;
  };
  const bulletList = (layout, part, entries) => {
    const box = place(layout, part, "s-bullets", "body");
    const list = document.createElement("ul");
    for (const entry of entries) {
      const li = document.createElement("li");
      li.append(entry.bullet ?? "");
      if (live && citable(entry)) {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "slide__cite";
        chip.textContent = sourceName(entry) || t("openSource");
        chip.title = t("openSource");
        chip.dir = "auto";
        chip.addEventListener("click", (event) => {
          event.stopPropagation();
          cite(entry).catch((e) => toast(e.message));
        });
        li.append(" ", chip);
      }
      list.append(li);
    }
    box.append(list);
  };
  const header = (title, kicker) => {
    place("header", "bar", "s-bar");
    text("header", "title", "s-title", "title", title);
    if (kicker) text("header", "kicker", "s-kicker", "kicker", kicker);
    text("header", "footer", "s-footer", "footer", deckTitle);
    text("header", "page", "s-page", "footer", String(number));
  };

  if (page.kind === "cover") {
    place("cover", "bar", "s-bar");
    text("cover", "title", "s-cover-title", "cover_title", page.title);
    if (page.subtitle) text("cover", "subtitle", "s-subtitle", "cover_subtitle", page.subtitle);
    if (page.meta) text("cover", "meta", "s-meta", "cover_meta", page.meta);
    return frame;
  }

  if (page.kind === "agenda") {
    header(page.title, "");
    const box = place("agenda", "body", "s-numbered", "body");
    const list = document.createElement("ol");
    for (const line of page.lines) {
      const li = document.createElement("li");
      li.textContent = line;
      list.append(li);
    }
    box.append(list);
    return frame;
  }

  if (page.kind === "takeaways") {
    header(page.title, "");
    takeawayCards(page.lines.length, geometry.takeaways.body).forEach((card, index) => {
      const [x, y, w, h] = mirror(card, rtl);
      const el = document.createElement("div");
      el.className = "s-box s-card";
      Object.assign(el.style, { left: `${x}%`, top: `${y}%`, width: `${w}%`, height: `${h}%` });
      const n = document.createElement("span");
      n.className = "s-card__number";
      n.style.fontSize = `calc(${pt.number} * 100cqw / 960)`;
      n.textContent = String(index + 1).padStart(2, "0");
      const line = document.createElement("p");
      line.className = "s-card__text";
      line.style.fontSize = `calc(${pt.body} * 100cqw / 960)`;
      line.textContent = page.lines[index];
      el.append(n, line);
      slide.append(el);
    });
    return frame;
  }

  header(page.title, page.kicker);
  const entries = page.items ?? [];

  if (page.layout === "stat") {
    text("stat", "stat", "s-stat", "stat", page.statValue);
    text("stat", "stat_label", "s-stat-label", "stat_label", page.statLabel);
    bulletList("stat", "body", entries);
  } else if (page.layout === "image") {
    bulletList("image", "body", entries);
    const figure = page.figure ?? {};
    const card = place("image", "figure", "s-figure");
    if (figure.asset_id != null && state.notebook?.chat_id) {
      const img = document.createElement("img");
      img.alt = figure.caption || "";
      img.loading = "lazy";
      img.src = `/chat/chats/${state.notebook.chat_id}/assets/${figure.asset_id}/chunks/${figure.chunk_order}/image?size=1024`;
      img.addEventListener("error", () => img.remove());
      card.append(img);
    }
    if (figure.caption) text("image", "caption", "s-caption", "caption", figure.caption);
  } else if (page.layout === "compare") {
    const left = entries.filter((entry) => entry.column === "left");
    const right = entries.filter((entry) => entry.column !== "left");
    text("compare", "left_label", "s-label", "label", page.leftLabel);
    bulletList("compare", "left", left);
    text("compare", "right_label", "s-label", "label", page.rightLabel);
    bulletList("compare", "right", right);
  } else if (page.layout === "quote") {
    const quote = entries.find((entry) => entry.quote) ?? entries[0];
    const rest = entries.filter((entry) => entry !== quote);
    const marks = rtl ? ["«", "»"] : ["“", "”"];
    text("quote", "quote", "s-quote", "quote", `${marks[0]}${quote?.bullet ?? ""}${marks[1]}`);
    const name = quote ? sourceName(quote) : "";
    if (name) text("quote", "attribution", "s-attribution", "kicker", `— ${name}`);
    if (rest.length) bulletList("quote", "body", rest);
  } else {
    bulletList("bullets", "body", entries);
  }
  return frame;
}
