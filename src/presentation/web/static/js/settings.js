// Two dialogs, both painted and saved from here.
//
// Chat settings (chat-settings-modal): models, temperature, output length,
// splitter, highlight color — everything that belongs to one notebook.
// Appearance (settings-modal): theme and language — everything that belongs
// to the interface instead, and needs no notebook to be open at all.

import { api } from "./api.js";
import { applyLang, t } from "./i18n.js";
import { toast } from "./soon.js";
import { state } from "./state.js";
import { $ } from "./dom.js";

let catalogue = null;
let onLangChange = () => {};

export function bindLangChange(handler) {
  onLangChange = handler;
}

const CONTROLS = ["temperature", "max-tokens", "chunk-size", "overlap-size", "highlight-color"];
const PICKERS = ["model-chat", "model-embed"];

function setDisabled(disabled) {
  CONTROLS.forEach((id) => { const el = $(id); if (el) el.disabled = disabled; });
  // Enabled again only by fill(), and only when the server can search.
  if (disabled && $("web-search")) $("web-search").disabled = true;
  if ($("guardrails")) $("guardrails").disabled = disabled;
  if (disabled && $("web-engine")) $("web-engine").disabled = true;

  // A picker is a div; the button inside it is the thing that disables.
  PICKERS.forEach((id) => {
    const button = $(id)?.querySelector(".picker__button");
    if (button) button.disabled = disabled;
  });

  if (disabled) closePicker();
}

const status = (message) => { $("settings-status").textContent = message ?? ""; };

// --- model names -------------------------------------------------------------

// 8b, 31b, e4b, 137m — a size or variant token, which reads as an acronym.
const SIZE = /\d/;

/** Mirrors SOURCES in utils/model_ids.py. Order does not matter; being the
 *  single list does — the prefix regex, the name cleaner and the badge all
 *  read from here, so teaching the UI about a new source is one edit. */
const SOURCES = ["local", "cloud", "nvidia", "openrouter", "anthropic", "google"];
const enabledProviders = new Map(PICKERS.map((id) => [id, new Set(SOURCES)]));

/** Sources whose discovery call has come back. Empty until the first slice
 *  lands. A model from a source that is still loading is pending, not gone —
 *  the difference between "your provider is slow" and "your model vanished". */
const loadedSources = new Set();
const QUALIFIED = new RegExp(`^(?:${SOURCES.join("|")})/`);
const SOURCE_PREFIX = new RegExp(`^(${SOURCES.join("|")})/`);

/** Which source an id names. Mirrors split_source: no known prefix is local. */
const sourceOf = (id) => id.match(SOURCE_PREFIX)?.[1] ?? "local";

/** Mirror of split_source in utils/model_ids.py: an id with no known prefix
 *  is local. Chats saved before there was a second host store a bare tag, and
 *  without this they would every one of them read "missing". */
const qualifyId = (id) => (QUALIFIED.test(id) ? id : `local/${id}`);

/** A readable name from an Ollama tag.
 *
 * "local/nomic-embed-text:latest"      -> "Nomic Embed Text"
 * "cloud/gemma4:31b"                   -> "Gemma4 31B"
 * "local/dimavz/whisper-tiny:…"        -> "Whisper Tiny"
 * "nvidia/meta/llama-3.2-11b-instruct" -> "Llama 3.2 11b Instruct"
 *
 * Deliberately one function: tags are a free-for-all and this will need
 * correcting as odd ones turn up.
 */
export function prettyModel(id) {
  const tag = id.replace(QUALIFIED, "");

  // Drop a publisher namespace, but only a leading one — the rest of the tag
  // never contains a slash.
  const withoutOwner = tag.includes("/") ? tag.slice(tag.lastIndexOf("/") + 1) : tag;

  const [name, variant = ""] = withoutOwner.split(":");

  const words = name
    .split(/[-_]/)
    .filter(Boolean)
    // A hosted model often carries a release date — claude-sonnet-4-20250514.
    // It is not part of the name a human reads, and rendered as a word it is
    // just eight digits of noise on the end of every Anthropic entry.
    .filter((word) => !/^\d{6,8}$/.test(word))
    // "llama3.1" is written "Llama 3.1" everywhere but in the tag. Split only
    // where a real word meets a number: "a12b" is one token (a mixture-of-
    // experts active-parameter count), and splitting it produced "A 12b".
    .flatMap((word) => (/^[a-z]\d/i.test(word) ? [word] : word.split(/(?<=[a-z])(?=\d)/i)))
    // 8b, 120b, e4b, a12b — a size, and sizes read as B not b. Anything else
    // is a word and only wants its first letter capitalised.
    .map((word) => (/^[a-z]?\d+(\.\d+)?b$/i.test(word)
      ? word.toUpperCase()
      : word.charAt(0).toUpperCase() + word.slice(1)));

  // ":latest" says nothing; any other variant is the useful half of the tag.
  if (variant && variant !== "latest") {
    const short = SIZE.test(variant) && variant.length <= 5;
    words.push(
      short ? variant.toUpperCase() : variant.charAt(0).toUpperCase() + variant.slice(1)
    );
  }

  return words.join(" ") || id;
}

/** source -> [css modifier, translation key].
 *
 * "missing" is not a source the backend returns — the picker invents it for an
 * id the catalogue no longer contains, so that a model pulled out from under a
 * chat says so instead of silently reading as local.
 */
const SOURCE_BADGES = {
  pending: ["pending", "modelLoading"],
  local: ["local", "modelLocal"],
  cloud: ["web", "modelWeb"],
  nvidia: ["vendor", "modelNvidia"],
  openrouter: ["vendor", "modelOpenrouter"],
  anthropic: ["anthropic", "modelAnthropic"],
  google: ["google", "modelGoogle"],
  missing: ["missing", "modelMissing"],
};

function badge(source) {
  const tag = document.createElement("span");
  const [modifier, key] = SOURCE_BADGES[source] ?? [];

  // A source the backend knows and this file does not: label it with its own
  // name rather than mislabelling it "Local", which is what the old two-way
  // `source === "cloud"` test did to everything that was not cloud.
  tag.className = `pill model-tag model-tag--${modifier ?? "vendor"}`;
  tag.textContent = key ? t(key) : source;

  return tag;
}

// --- model pickers -----------------------------------------------------------

// Which picker is open, so opening one closes the other.
let openPicker = null;

function closePicker() {
  if (!openPicker) return;
  openPicker.classList.remove("is-open");
  openPicker.querySelector(".picker__list").hidden = true;
  openPicker.querySelector(".picker__button").setAttribute("aria-expanded", "false");
  openPicker = null;
}

function togglePicker(picker) {
  const wasOpen = openPicker === picker;
  closePicker();
  if (wasOpen) return;

  picker.classList.add("is-open");
  picker.querySelector(".picker__list").hidden = false;
  picker.querySelector(".picker__button").setAttribute("aria-expanded", "true");
  openPicker = picker;
}

/** What to badge an id the catalogue does not (yet) contain.
 *
 * "missing" only once the source it names has actually answered. Providers
 * load independently, so before this existed a configured NVIDIA model was
 * badged MISSING for the tens of seconds that discovery takes — telling the
 * user their model was gone when it was merely slow.
 */
function absentBadge(id) {
  return loadedSources.has(sourceOf(id)) ? "missing" : "pending";
}


/** The button face: the chosen model's name and where it lives. */
function paintCurrent(picker, model, selected) {
  const face = picker.querySelector(".picker__current");
  face.replaceChildren();

  const name = document.createElement("span");
  name.className = "picker__name";
  name.textContent = selected ? prettyModel(selected) : "—";
  face.append(name);

  if (selected) face.append(badge(model ? model.source : absentBadge(selected)));
}

/** Is *id* anywhere in the catalogue, even in the other list? */
function knownElsewhere(id) {
  if (!catalogue) return false;

  return [...(catalogue.chat ?? []), ...(catalogue.embedding ?? [])]
    .some((model) => model.id === id);
}

// --- parameter size ----------------------------------------------------------

/** "8.0B" / "37.76M" / "11B" -> billions of parameters, or null.
 *
 * Both sources speak this spelling: Ollama reports it in its tag list, and
 * NvidiaModelController parses it out of the model name, since NVIDIA
 * publishes no count of its own. A model that advertises no size gets null
 * and sorts last, rather than being guessed at.
 */
function billions(parameters) {
  const match = /^([\d.]+)\s*([BM])$/i.exec(String(parameters ?? "").trim());

  if (!match) return null;

  const value = Number(match[1]);

  if (!Number.isFinite(value)) return null;

  return match[2].toUpperCase() === "M" ? value / 1000 : value;
}

/** The size bands the picker groups by, in order — first match wins.
 *
 * Written as predicates rather than upper bounds because the boundaries are
 * not uniform: "under 8B" excludes 8B and "8B – 30B" includes 30B, so one
 * shared comparison would file a 30B model under "over 30B" and contradict
 * the heading directly above it.
 */
const SIZE_BANDS = [
  { key: "sizeSmall", holds: (size) => size < 8 },
  { key: "sizeMedium", holds: (size) => size <= 30 },
  { key: "sizeLarge", holds: () => true },
];

const UNKNOWN_BAND = { key: "sizeUnknown", holds: () => false };

function bandOf(model) {
  const size = billions(model.parameters);

  if (size === null) return UNKNOWN_BAND;

  return SIZE_BANDS.find((band) => band.holds(size)) ?? SIZE_BANDS.at(-1);
}

function subHeading(band) {
  const heading = document.createElement("p");
  heading.className = "picker__group picker__group--size";
  heading.textContent = t(band.key);

  return heading;
}

function groupHeading(source) {
  const heading = document.createElement("p");
  heading.className = "picker__group";

  const [, key] = SOURCE_BADGES[source] ?? [];
  heading.textContent = key ? t(key) : source;

  return heading;
}

function capabilityTag(capability) {
  const tag = document.createElement("span");
  tag.className = "pill model-capability";
  // Ollama reports more than these — "audio", "insert" — and an unmapped one
  // used to fall through as the raw lowercase string, so a Gemma 4 row read
  // "Text Image audio Tools Thinking". Capitalise the fallback so a capability
  // nobody has translated yet still looks like the others.
  tag.textContent = {
    completion: t("capabilityText"),
    embedding: t("capabilityEmbedding"),
    vision: t("capabilityImage"),
    tools: t("capabilityTools"),
    thinking: t("capabilityThinking"),
  }[capability] ?? capability.charAt(0).toUpperCase() + capability.slice(1);
  return tag;
}

function providerToggles(picker, options) {
  const controls = document.createElement("div");
  controls.className = "picker__providers segmented";

  for (const source of SOURCES) {
    if (!options.some((model) => model.source === source)) continue;

    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn btn--seg picker__provider";
    button.textContent = SOURCE_BADGES[source]?.[1] ? t(SOURCE_BADGES[source][1]) : source;
    button.setAttribute("aria-pressed", String(enabledProviders.get(picker.id).has(source)));
    button.classList.toggle("is-active", enabledProviders.get(picker.id).has(source));
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      const enabled = enabledProviders.get(picker.id);
      if (enabled.has(source)) enabled.delete(source);
      else enabled.add(source);
      fill(picker, options, picker.dataset.selected);
    });
    controls.append(button);
  }

  return controls;
}

/** Rebuild one picker from the catalogue, one group per source.
 *
 * *selected* is a qualified id. Groups appear in SOURCES order and an empty
 * one is not drawn at all — a cloud host that is down should leave no trace
 * in the list rather than an empty heading.
 */
function fill(picker, options, selected) {
  const list = picker.querySelector(".picker__list");
  list.replaceChildren();
  picker.dataset.selected = selected ?? "";

  const enabled = enabledProviders.get(picker.id);
  list.append(providerToggles(picker, options));

  const wanted = selected ? qualifyId(selected) : null;
  const chosen = options.find((m) => m.id === wanted);

  let rows = options.filter((model) => enabled.has(model.source));

  // The model this notebook is actually using stays in the list even when its
  // provider is filtered out. Without this, toggling off "Local" hid the very
  // row marked active while the button above still read "Gemma 4 E4B Local" —
  // the list contradicting the face. `chosen` is found in the *unfiltered*
  // options, so the not-in-catalogue branch below never covered this case.
  if (chosen && !rows.some((model) => model.id === wanted)) {
    rows = [chosen, ...rows];
  }

  if (wanted && !chosen) {
    if (knownElsewhere(wanted)) {
      // The catalogue has it, this list does not: a model whose kind was
      // reclassified — llama3.1:8b answers an embed probe but reports only
      // `completion`, so it is no longer offered for embedding. The notebook
      // using it still works, so it stays selectable in its own group.
      // Calling that "Missing" would tell the user something untrue.
      rows = [{ id: wanted, source: sourceOf(wanted) }, ...rows];
    } else {
      // Not in the catalogue. That is only "missing" once the source it names
      // has actually answered — providers load independently and NVIDIA's
      // discovery takes tens of seconds, during which the configured embedding
      // model was being badged MISSING purely for being slow.
      list.append(row({ id: wanted, source: absentBadge(wanted) }, picker, true));
    }
  }

  for (const source of SOURCES) {
    const group = rows.filter((model) => model.source === source);

    if (!group.length) continue;

    list.append(groupHeading(source));

    // Then by size within the source: a second heading per band, smallest
    // first, and the bands that hold nothing are not drawn.
    for (const band of [...SIZE_BANDS, UNKNOWN_BAND]) {
      const banded = group
        .filter((model) => bandOf(model) === band)
        .sort((a, b) => (billions(a.parameters) ?? 0) - (billions(b.parameters) ?? 0)
                        || a.id.localeCompare(b.id));

      if (!banded.length) continue;

      list.append(subHeading(band));

      for (const model of banded) {
        list.append(row(model, picker, model.id === wanted));
      }
    }
  }

  paintCurrent(picker, chosen ?? rows.find((model) => model.id === wanted), wanted);
}

function row(model, picker, active) {
  const option = document.createElement("button");
  option.type = "button";
  option.className = "picker__option";
  option.setAttribute("role", "option");
  option.setAttribute("aria-selected", String(Boolean(active)));
  if (active) option.classList.add("is-active");

  const name = document.createElement("span");
  name.className = "picker__name";
  name.textContent = prettyModel(model.id);

  option.append(name, badge(model.source));

  // available === false is a checked "your account cannot call this"; null is
  // "not checked yet" and must look like any other row, since most models are
  // never probed at all. Still selectable on purpose: the verdict is cached
  // for the life of the process, so a user who tops up their credit or waits
  // out a quota window must not be locked out of a model that now works.
  if (model.available === false) {
    option.classList.add("is-unavailable");
    option.title = model.unavailable_reason ?? "";

    const why = document.createElement("span");
    why.className = "pill model-tag model-tag--unavailable";
    why.textContent = model.unavailable_reason ?? t("modelUnavailable");
    option.append(why);
  }

  const capabilities = model.capabilities ?? (picker.dataset.kind === "chat" ? ["completion"] : ["embedding"]);
  capabilities.forEach((capability) => option.append(capabilityTag(capability)));

  if (model.parameters) {
    const size = document.createElement("span");
    size.className = "picker__params";
    size.textContent = model.parameters;
    option.append(size);
  }

  if (model.dimensions) {
    const dims = document.createElement("span");
    dims.className = "picker__dims";
    dims.textContent = `${model.dimensions}d`;
    option.append(dims);
  }

  option.addEventListener("click", () => {
    closePicker();
    choose(picker, model.id);
  });

  return option;
}

function choose(picker, id) {
  if (picker.dataset.kind === "chat") {
    saveModels({ generation_model: id });
  } else {
    saveModels({ embedding_model: id }, { rebuilds: true });
  }
}

/** Fold one provider's slice into what is already on screen.
 *
 * Union by id rather than replace: each request answers for its own sources
 * only, so the slow one must not drop what the fast ones already delivered.
 */
function mergeCatalogue(partial) {
  const union = (existing, incoming) => {
    const byId = new Map((existing ?? []).map((m) => [m.id, m]));
    for (const model of incoming ?? []) byId.set(model.id, model);
    return [...byId.values()].sort((a, b) => a.id.localeCompare(b.id));
  };

  catalogue = {
    chat: union(catalogue?.chat, partial.chat),
    embedding: union(catalogue?.embedding, partial.embedding),
    // Every slice reports the same configured defaults; keep the first.
    current: catalogue?.current ?? partial.current,
  };

  if (state.notebook) showFor(state.notebook);
}

/** The chat models the app can use (as discovered so far), for the voice model picker. */
export const chatModels = () => catalogue?.chat ?? [];

export async function loadCatalogue() {
  catalogue = null;
  loadedSources.clear();

  // Discovery cost is wildly uneven: the configured hosted models need no
  // network call at all, an Ollama host answers in well under a second, and
  // NVIDIA's two-pass entitlement check walks eighty models and takes tens of
  // seconds on a cold cache. Waiting for all of it meant an empty picker for
  // the length of the slowest provider. These run together and each paints the
  // moment it lands.
  const slices = [
    [["anthropic", "google"], () => api.quickModels()],
    [["local", "cloud"], () => api.listModels(true, "local,cloud")],
    [["nvidia"], () => api.listModels(true, "nvidia")],
    // A single listing call with no probing, but hundreds of entries.
    [["openrouter"], () => api.listModels(true, "openrouter")],
  ];

  await Promise.all(
    slices.map(async ([sources, slice]) => {
      try {
        const partial = await slice();
        sources.forEach((source) => loadedSources.add(source));
        mergeCatalogue(partial);
      } catch (error) {
        // One provider being unreachable must not blank the others, so this
        // reports and returns instead of rejecting the whole load.
        status(error.message);
      }
    })
  );
}

// --- painting the active notebook's values ------------------------------------

function slider(id, valueId, value, format = (v) => v) {
  $(id).value = value;
  $(valueId).textContent = format(value);
}

export function showFor(notebook) {
  if (!notebook) {
    setDisabled(true);
    status("");
    return;
  }

  if (catalogue) {
    fill($("model-chat"), catalogue.chat, notebook.generation_model ?? catalogue.current.chat);
    fill($("model-embed"), catalogue.embedding, notebook.embedding_model ?? catalogue.current.embedding);
  }

  paintModelLine(notebook);

  slider("temperature", "temp-value", notebook.temperature ?? 0.1, (v) => Number(v).toFixed(1));
  slider("max-tokens", "tokens-value", notebook.max_tokens ?? 4096);
  slider("chunk-size", "chunk-value", notebook.chunk_size ?? 500);
  slider("overlap-size", "overlap-value", notebook.overlap_size ?? 50);

  $("highlight-color").value = notebook.highlight_color ?? "#ffff00";

  $("web-search").checked = Boolean(notebook.web_search);
  // Global, not per notebook: the same value in every notebook's settings.
  $("guardrails").checked = Boolean(notebook.guardrails_enabled);
  paintEngine(notebook);

  setDisabled(false);
  // Only switchable when the server has a search backend (WEB_SEARCH_PROVIDER).
  const webAvailable = Boolean(notebook.web_search_available);
  $("web-search").disabled = !webAvailable;
  $("web-search-field").title = webAvailable ? "" : t("webSearchUnavailable");
  status("");
}

// --- saving -------------------------------------------------------------------

/** The search engine picker: the app-wide choice, among the engines set up. */
function paintEngine(notebook) {
  const select = $("web-engine");
  const providers = notebook.web_search_providers ?? [];
  for (const option of select.options) option.disabled = !providers.includes(option.value);
  select.value = notebook.web_search_provider || providers[0] || "searxng";
  select.disabled = providers.length < 2;
  const hint = !providers.length
    ? t("webSearchUnavailable")
    : !providers.includes("tavily") ? t("webEngineTavilyMissing") : t("webEngineHint");
  $("web-engine-hint").textContent = hint;
}

async function saveEngine(select) {
  try {
    const result = await api.setAppSettings({ web_search_provider: select.value });
    if (state.notebook) {
      state.notebook.web_search_provider = result.web_search_provider;
      state.notebook.web_search_providers = result.web_search_providers;
    }
    status(t("webEngineSaved").replace("{name}", select.options[select.selectedIndex].textContent));
  } catch (error) {
    if (state.notebook) paintEngine(state.notebook);
    status(error.message);
  }
}

/** The guardrails switch is app-wide (every notebook, every user), so it is
 * saved on its own endpoint rather than with the notebook's settings. */
async function saveGuardrails(box) {
  try {
    const result = await api.setAppSettings({ guardrails_enabled: box.checked });
    if (state.notebook) state.notebook.guardrails_enabled = result.guardrails_enabled;
    box.checked = result.guardrails_enabled;
    status(t(result.guardrails_enabled ? "guardrailsOn" : "guardrailsOff"));
  } catch (error) {
    box.checked = !box.checked;
    status(error.message);
  }
}

async function saveSettings(patch) {
  if (!state.notebook) return;

  try {
    const result = await api.setSettings(state.notebook.chat_id, patch);
    Object.assign(state.notebook, result);
    status(t("saved"));
    // No repaint here on purpose: these come from sliders and a color input,
    // which already show their own value, and redrawing mid-drag would fight
    // the thumb. The model pickers are the opposite case — nothing else
    // updates them.
  } catch (error) {
    status(error.message);
    showFor(state.notebook);
  }
}

async function saveModels(patch, { rebuilds } = {}) {
  if (!state.notebook) return;

  setDisabled(true);
  status(rebuilds ? `${t("reindexed")}…` : "…");

  try {
    const result = await api.setModels(state.notebook.chat_id, patch);
    Object.assign(state.notebook, result);

    // Repaint from the saved notebook. Without this the request succeeded and
    // nothing on screen moved: the picker face still named the old model and
    // the footer still echoed it, so the only way to see that a choice had
    // taken was to reload the page. The failure path has always repainted —
    // it was the success path that left the UI lying.
    showFor(state.notebook);

    status(
      result.reindexed_chunks
        ? `${t("reindexed")} ${result.reindexed_chunks} ${t("chunks")}`
        : t("saved")
    );
  } catch (error) {
    status(error.message);
    showFor(state.notebook);
  } finally {
    setDisabled(false);
  }
}

/** Fire *fn* once the user stops dragging, not on every pixel. */
function debounce(fn, wait = 400) {
  let timer = 0;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), wait);
  };
}

function bindSlider(id, valueId, key, format = (v) => v) {
  const input = $(id);
  const save = debounce((value) => saveSettings({ [key]: value }));

  input.addEventListener("input", () => {
    // The readout follows the thumb; the request waits for the drag to end.
    $(valueId).textContent = format(input.value);
    save(Number(input.value));
  });
}

/** Same debounce-then-PATCH shape as a slider, for a plain string value.
 *  <input type="color"> fires "input" continuously while dragging inside the
 *  native picker, exactly like a range does — the debounce matters here too. */
function bindColor(id, key) {
  const input = $(id);
  const save = debounce((value) => saveSettings({ [key]: value }));

  input.addEventListener("input", () => save(input.value));
}

// --- the dialogs ----------------------------------------------------------------

/** Theme + language. Needs no notebook — both already paint themselves
 *  (bindTheme/applyLang) independently of anything here. */
export function openAppearance() {
  $("settings-modal").hidden = false;
}

/** Models, generation knobs, splitter, highlight color — one notebook's. */
export function openChatSettings() {
  $("chat-settings-modal").hidden = false;
  showFor(state.notebook);
}

/** Whichever modal a click landed inside. Generic because there are now two:
 *  a backdrop or close button says nothing about which one it belongs to. */
function closeModal(el) {
  el.closest(".modal").hidden = true;
}

/** The footer echo of the two models this notebook actually uses.
 *
 * It used to print GET /nlp/health, which is the server's .env default — so
 * it contradicted the pickers directly above it and made a chosen model look
 * ignored. The per-chat model was working all along; this line was lying.
 */
function paintModelLine(notebook) {
  const host = $("backend-info");
  host.replaceChildren();
  host.className = "modelline";

  if (!notebook) return;

  const chat = notebook.generation_model ?? catalogue?.current.chat;
  const embed = notebook.embedding_model ?? catalogue?.current.embedding;

  const known = (id, list) => (list ?? []).find((m) => m.id === qualifyId(id));

  for (const [id, list] of [[chat, catalogue?.chat], [embed, catalogue?.embedding]]) {
    if (!id) continue;

    if (host.childElementCount) {
      const dot = document.createElement("span");
      dot.textContent = "·";
      host.append(dot);
    }

    const name = document.createElement("span");
    name.textContent = prettyModel(id);
    host.append(name, badge(known(id, list)?.source ?? "missing"));
  }
}

/** Still worth surfacing a broken backend, just not in the model line. */
export async function showBackend() {
  try {
    const health = await api.health();

    if (health.status !== "ok") {
      const failed = Object.entries(health.checks)
        .filter(([, c]) => c.status !== "ok")
        .map(([name]) => name);
      toast(`Backend degraded: ${failed.join(", ")}`);
    }
  } catch {
    toast("Backend unreachable");
  }
}

export function bindSettings() {
  $("btn-settings").addEventListener("click", openAppearance);
  $("btn-chat-settings").addEventListener("click", openChatSettings);

  document.querySelectorAll("[data-close-modal]").forEach((el) =>
    el.addEventListener("click", () => closeModal(el))
  );

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;

    // An open list swallows the first Escape; a modal only closes once
    // there is nothing nested left to dismiss.
    if (openPicker) {
      event.stopPropagation();
      closePicker();
      return;
    }

    // Whichever of the two happens to be open — at most one is, since
    // nothing offers a way to open the second from within the first.
    const open = document.querySelector(".modal:not([hidden])");
    if (open) open.hidden = true;
  });

  PICKERS.forEach((id) => {
    const picker = $(id);
    picker.querySelector(".picker__button")
      .addEventListener("click", () => togglePicker(picker));
  });

  // Clicking anywhere else closes the open list. Capture, because an option's
  // own click stops here first and closes it deliberately.
  document.addEventListener("click", (event) => {
    if (openPicker && !event.target.closest(".picker")) closePicker();
  });

  bindSlider("temperature", "temp-value", "temperature", (v) => Number(v).toFixed(1));
  bindSlider("max-tokens", "tokens-value", "max_tokens");
  bindSlider("chunk-size", "chunk-value", "chunk_size");
  bindSlider("overlap-size", "overlap-value", "overlap_size");
  bindColor("highlight-color", "highlight_color");
  $("web-search").addEventListener("change", (event) => saveSettings({ web_search: event.target.checked }));
  $("guardrails").addEventListener("change", (event) => saveGuardrails(event.target));
  $("web-engine").addEventListener("change", (event) => saveEngine(event.target));

  document.querySelectorAll(".btn--lang").forEach((btn) => {
    btn.addEventListener("click", () => {
      applyLang(btn.dataset.lang);
      onLangChange();
    });
  });
}
