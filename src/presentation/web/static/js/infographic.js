// Right panel: the infographic, one tall poster.
//
// Facts arrive batch by batch and show as a plain list on the poster while it
// is being written; once every batch is in, the final pass lays them out in
// blocks (stats, a chart, a timeline, steps, a comparison, points). The poster
// is an SVG drawn by infographic_svg.js in one of the slide deck's themes; the
// SVG and PNG downloads are that same picture with the fonts embedded. A click
// on a fact opens the page it came from.

import { $ } from "./dom.js";
import { api } from "./api.js";
import { citable, cite, generate, resume } from "./artifacts.js";
import { download, fileName, hidePanel, showPanel } from "./studio_panel.js";
import { infoMarkdown, infoShape, posterRtl, posterSvg } from "./infographic_svg.js";
import { languageQuestion } from "./studio_language.js";
import { t } from "./i18n.js";
import { toast } from "./soon.js";
import { state } from "./state.js";

const KIND = "infographic";
const THEME_KEY = "notebookllm.infographicTheme";
const LANG_KEY = "notebookllm.infographicLanguage";
// The poster's fonts, embedded in the downloads: the app's own Plex Arabic
// (which carries Latin too) in the weights the poster uses.
const EMBEDDED_WEIGHTS = ["400", "600", "700"];

let items = [];
let status = "";
let design = null;
let designing = null;
let question = null;
let fonts = null;

export function bindInfographic() {
  $("btn-infographic")?.addEventListener("click", async () => {
    open();
    const existing = await resume(KIND, { onItems: setItems, onStatus: setStatus });
    if (!existing) askLanguage();
  });

  question = languageQuestion({
    panel: "infographic",
    ask: "infographic-language",
    attr: "info-lang",
    key: LANG_KEY,
    choosingClass: "infographic--choosing",
    onPick: (language) => generate(KIND, { onItems: setItems, onStatus: setStatus, language }),
  });

  $("infographic-close")?.addEventListener("click", () => hidePanel("infographic", items.length > 0));
  $("infographic-again")?.addEventListener("click", askLanguage);

  $("infographic-theme")?.addEventListener("change", (event) => {
    localStorage.setItem(THEME_KEY, event.target.value);
    render();
  });

  $("infographic-enlarge")?.addEventListener("click", () => setExpanded(true));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && expanded()) {
      setExpanded(false);
      event.preventDefault();
    }
  });

  $("infographic-body")?.addEventListener("click", (event) => {
    const target = event.target.closest?.("[data-n]");
    const item = target ? items[Number(target.dataset.n)] : null;
    if (item && citable(item)) {
      cite(item).catch((error) => toast(error.message));
      return;
    }
    if (expanded() && !event.target.closest("svg")) setExpanded(false);
  });

  $("infographic-copy")?.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(infoMarkdown(infoShape(items, other()), sourceName, labels()));
      toast(t("copied"));
    } catch (error) {
      toast(error.message);
    }
  });

  $("infographic-svg")?.addEventListener("click", async () => {
    try {
      const { svg } = poster(await fontCss());
      download(fileName(state.notebook?.title, KIND, "svg"), svg, "image/svg+xml;charset=utf-8");
    } catch (error) {
      toast(error.message);
    }
  });

  $("infographic-png")?.addEventListener("click", async () => {
    try {
      download(fileName(state.notebook?.title, KIND, "png"), await png());
    } catch (error) {
      toast(error.message);
    }
  });
}

/** Show an existing poster when the notebook opens, without generating one. */
export async function repaintInfographic() {
  items = [];
  status = "";
  // Clear the last notebook's poster at once: an open panel must never show
  // another notebook's facts while this one's are fetched.
  render();
  const set = await resume(KIND, { onItems: setItems, onStatus: setStatus });
  if ($("infographic")?.hidden) return;
  if (set) {
    question?.hide();
    render();
  } else {
    askLanguage();
  }
}

function askLanguage() {
  items = [];
  render();
  question?.ask();
}

function open() {
  question?.hide();
  showPanel("infographic");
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

function expanded() {
  return $("infographic-body")?.classList.contains("infographic--expanded") ?? false;
}

function setExpanded(on) {
  $("infographic-body")?.classList.toggle("infographic--expanded", on);
  render();
}

/** The slide deck's design (its themes), fetched once per page load. */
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
  const select = $("infographic-theme");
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

function rtl() {
  return posterRtl(infoShape(items));
}

/** Fixed words on the poster, in the poster's language, whatever the app's. */
function labels() {
  const words = design?.labels[rtl() ? "rtl" : "ltr"] ?? {};
  return { takeaway: rtl() ? "الخلاصة" : "Key takeaway", sources: words.sources ?? t("sources") };
}

function other() {
  return design?.labels[rtl() ? "rtl" : "ltr"]?.other ?? t("slidesMore");
}

function poster(fontCssText = "") {
  const shape = infoShape(items, other());
  const names = [...new Set(items.map(sourceName).filter(Boolean))];
  return posterSvg(shape, theme(), {
    labels: labels(),
    sources: names,
    fallbackTitle: state.notebook?.title || t("infographic"),
    fontCss: fontCssText,
  });
}

/** @font-face rules for the poster's fonts, with each file inlined, fetched once. */
function fontCss() {
  fonts ??= (async () => {
    const css = await (await fetch("/static/css/fonts.css")).text();
    const faces = (css.match(/@font-face\s*{[^}]*}/g) ?? []).filter(
      (face) =>
        face.includes("IBM Plex Sans Arabic") &&
        EMBEDDED_WEIGHTS.some((weight) => face.includes(`font-weight: ${weight};`)) &&
        !face.includes("latin-ext"),
    );
    const inlined = await Promise.all(
      faces.map(async (face) => {
        const url = /url\(([^)]+)\)/.exec(face)?.[1]?.replace(/['"]/g, "");
        if (!url) return face;
        const bytes = new Uint8Array(await (await fetch(url)).arrayBuffer());
        let binary = "";
        for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
        return face.replace(/url\([^)]+\)/, `url(data:font/woff2;base64,${btoa(binary)})`);
      }),
    );
    return inlined.join("\n");
  })().catch((error) => {
    fonts = null;
    throw error;
  });
  return fonts;
}

/** The poster as a PNG at twice its size, painted from the same SVG. */
async function png() {
  const { svg, height } = poster(await fontCss());
  const url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml;charset=utf-8" }));
  try {
    const image = new Image();
    image.decoding = "sync";
    await new Promise((resolve, reject) => {
      image.onload = resolve;
      image.onerror = () => reject(new Error(t("infographicPngFailed")));
      image.src = url;
    });
    const canvas = document.createElement("canvas");
    canvas.width = image.naturalWidth * 2 || 2160;
    canvas.height = (image.naturalHeight || height) * 2;
    canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
    return await new Promise((resolve, reject) =>
      canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error(t("infographicPngFailed")))), "image/png"),
    );
  } finally {
    URL.revokeObjectURL(url);
  }
}

function render() {
  const panel = $("infographic");
  if (!panel || panel.hidden) return;
  loadDesign();

  const body = $("infographic-body");
  const note = $("infographic-status");
  const counter = $("infographic-count");
  const exportable = items.length > 0 && status !== "generating" && design;

  if (counter) counter.textContent = items.length ? String(items.length) : "";
  for (const id of ["infographic-svg", "infographic-png", "infographic-copy"]) {
    const button = $(id);
    if (button) button.hidden = !exportable;
  }
  const enlarge = $("infographic-enlarge");
  if (enlarge) enlarge.hidden = !items.length;

  if (note) {
    note.textContent = status === "generating" ? (items.length ? t("studioStillAdding") : t("studioWorking")) : "";
    note.classList.toggle("busy", status === "generating");
    note.hidden = !note.textContent;
  }

  if (!body) return;
  if (!items.length || !design) {
    body.textContent = !items.length && status !== "generating" ? t("studioNothingYet") : "";
    return;
  }

  // Our own markup: every text in it went through xml() in posterSvg.
  body.innerHTML = poster().svg;
  const svg = body.querySelector("svg");
  if (svg) {
    svg.removeAttribute("width");
    svg.removeAttribute("height");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", infoShape(items).title || state.notebook?.title || t("infographic"));
  }
  for (const group of body.querySelectorAll("[data-n]")) {
    const item = items[Number(group.dataset.n)];
    if (!item) continue;
    const tip = document.createElementNS("http://www.w3.org/2000/svg", "title");
    tip.textContent = `${item.text}${sourceName(item) ? ` — ${sourceName(item)}` : ""}`;
    group.prepend(tip);
    if (citable(item)) group.classList.add("is-citable");
  }
  if (expanded()) {
    const hint = document.createElement("p");
    hint.className = "slides__hint";
    hint.textContent = t("closeEnlargedPoster");
    body.append(hint);
  }
}
