// Middle panel: the transcript, and streaming an answer into it.

import { api } from "./api.js";
import { t } from "./i18n.js";
import { citationLabel, citationTitle, isWebLink, linkedHint } from "./citation_label.js";
import { renderInto } from "./markdown.js";
import { usedWeb, webStatusText } from "./web_status.js";
import { state } from "./state.js";
import { $ } from "./dom.js";

const messages = () => $("messages");

// Clicking a citation opens the source in the sources panel. Registered from
// app.js rather than imported, matching bindSourcesChanged — the two panels
// stay unaware of each other and there is no import edge between them.
let onCitationClick = null;

export function bindCitationClick(handler) {
  onCitationClick = handler;
}

// Copying and saving are owned by other modules — the clipboard primitive by
// clipboard.js, the upload by sources.js. Registered from app.js so chat.js
// gains no import edge to either.
let onCopyAnswer = null;
let onSaveAnswer = null;

export function bindAnswerActions({ copy, save }) {
  onCopyAnswer = copy;
  onSaveAnswer = save;
}

export function clear() {
  messages().replaceChildren();
}

// How far from the bottom still counts as "following along". Roughly one line
// of text plus the gap, so a stray trackpad nudge does not read as intent.
const FOLLOW_SLACK = 120;

function nearBottom(el) {
  return el.scrollHeight - el.scrollTop - el.clientHeight < FOLLOW_SLACK;
}

function scrollToEnd() {
  const el = $("transcript");
  el.scrollTop = el.scrollHeight;
}

/** Keep the newest text in view — but only while the reader is at the bottom.
 *
 * Called after each render rather than after each delta. frameRenderer only
 * schedules a frame; the DOM is not mutated until that frame runs, so
 * scrolling straight after update() measured a scrollHeight that did not yet
 * include the new text and left the transcript one paint behind forever. It
 * unstuck itself when generation stopped only because the final flush renders
 * synchronously before its scroll.
 */
function followEnd() {
  const el = $("transcript");
  if (following) el.scrollTop = el.scrollHeight;
}

// Scrolling up during an answer means "I am reading" — the transcript stops
// chasing the bottom until the reader returns there.
let following = true;

// The in-flight answer, so Stop has something to abort.
let inFlight = null;

/** Stop the answer being generated, keeping whatever has arrived so far. */
export function stopAnswer() {
  inFlight?.abort();
}

export function bindTranscript() {
  const el = $("transcript");
  el.addEventListener("scroll", () => { following = nearBottom(el); }, { passive: true });
}

/** Render Markdown into *el*, at most once per animation frame.
 *
 * A reasoning answer arrives as hundreds of small deltas, and each one
 * re-parses the whole text so far. Coalescing onto frames keeps that off the
 * critical path — the browser paints once per frame regardless.
 */
function frameRenderer(el, { onRender } = {}) {
  let pending = "";
  let frame = 0;

  const paint = () => {
    frame = 0;
    renderInto(el, pending);
    onRender?.();
  };

  return {
    update(text) {
      pending = text;
      if (!frame) frame = requestAnimationFrame(paint);
    },
    // The last delta may land between frames; flush so nothing is dropped.
    flush() {
      if (frame) cancelAnimationFrame(frame);
      paint();
    },
  };
}

// textContent everywhere, never innerHTML, so a document containing markup is
// shown as text rather than injected into the page.
function bubble(role) {
  const wrap = document.createElement("article");
  wrap.className = `msg msg--${role}`;

  const label = document.createElement("span");
  label.className = "msg__role";
  label.textContent = role === "user" ? t("you") : t("assistant");

  const body = document.createElement("div");
  body.className = "msg__body";

  wrap.append(label, body);
  messages().append(wrap);
  scrollToEnd();

  return { wrap, body };
}

function citationsBlock(citations) {
  const details = document.createElement("details");
  details.className = "sources-block";

  const summary = document.createElement("summary");
  summary.textContent = `${t("citations")} (${citations.length})`;

  const list = document.createElement("ul");
  list.className = "sources-block__list";

  for (const cite of citations) {
    const item = document.createElement("li");
    item.className = "sources-block__item";

    const num = document.createElement("span");
    num.className = "sources-block__num";
    num.textContent = `[${cite.num}]`;

    // The label used to end in `· #<chunk_order>`, which reads like a page
    // number and is not one — it counts chunks within the document. A chunk
    // is an artefact of how the text was cut up and means nothing to a reader.
    // A video is cited by the moment the passage is spoken, a PDF by its page.
    const label = citationLabel(cite, t);

    // Clickable whenever the chunk it names still exists — page_number is a
    // PDF-only concept (a .txt/.md chunk has none) but /locate finds its own
    // highlight from chunk_order alone. Neither exists for a citation stored
    // before locating was added, or whose chunk has since been deleted.
    const canOpen =
      cite.asset_id !== null &&
      cite.asset_id !== undefined &&
      cite.chunk_order !== null &&
      cite.chunk_order !== undefined;

    let source;

    if (isWebLink(cite)) {
      // A web page opens where it lives, in a new tab. Only http(s): the
      // URL came from a search engine, not from this app.
      source = document.createElement("a");
      source.className = "sources-block__link sources-block__link--web";
      source.href = cite.url;
      source.target = "_blank";
      source.rel = "noopener noreferrer";
      source.title = citationTitle(cite, t);
    } else if (canOpen) {
      // A button, not an anchor: this opens a panel in place, and an <a href>
      // would offer "open in new tab" on a URL that is not a page.
      source = document.createElement("button");
      source.type = "button";
      source.className = "sources-block__link";
      source.title = citationTitle(cite, t);
      source.addEventListener("click", () => {
        onCitationClick?.(cite.asset_id, cite.page_number, cite.chunk_order);
      });
    } else {
      source = document.createElement("span");
    }

    source.textContent = label;

    // A figure or an uploaded picture: a small thumbnail in front of the
    // label, so the reader can see what was cited before opening it.
    if (cite.kind === "image" && canOpen && state.notebook?.chat_id) {
      const thumb = document.createElement("img");
      thumb.className = "sources-block__thumb";
      thumb.loading = "lazy";
      thumb.alt = t("imageCitation");
      thumb.src = api.chunkImageUrl(state.notebook.chat_id, cite.asset_id, cite.chunk_order);
      source.prepend(thumb);
    }

    const score = document.createElement("span");
    score.className = "sources-block__score";
    score.textContent = cite.score ?? "";

    item.append(num, source, score);

    // Brought in by a link rather than found by the search: say with what.
    const hint = linkedHint(cite, t);
    if (hint) {
      const linked = document.createElement("span");
      linked.className = "sources-block__linked";
      linked.textContent = hint;
      item.append(linked);
    }
    list.append(item);
  }

  details.append(summary, list);
  return details;
}

/** One memory fact as a list item — shared between memoryBlock below (an
 * answer's "▸ Memory (n)" disclosure) and the composer's memory-search
 * button (static/js/memory.js), which renders the same shape into a
 * standalone panel instead of a `<details>` under an answer.
 */
export function memoryFactItem(mem) {
  const item = document.createElement("li");
  item.className = "sources-block__item";

  const num = document.createElement("span");
  num.className = "sources-block__num";
  num.textContent = `[${mem.num}]`;

  const label = document.createElement("span");
  label.textContent = mem.description;

  item.append(num, label);
  return item;
}

/** The facts an answer was personalised with — same disclosure-triangle
 * pattern as citationsBlock, but nothing here is clickable: a memory fact
 * has no page to open.
 */
function memoryBlock(memories) {
  const details = document.createElement("details");
  details.className = "sources-block";

  const summary = document.createElement("summary");
  summary.textContent = `${t("memory")} (${memories.length})`;

  const list = document.createElement("ul");
  list.className = "sources-block__list";
  memories.forEach((mem) => list.append(memoryFactItem(mem)));

  details.append(summary, list);
  return details;
}

/** One action button. `soon` marks the ones with nothing behind them yet.
 *
 * The i18n key is kept on the element as well as resolved, because applyLang
 * only re-reads [data-i18n] and these are built in JS — without it the labels
 * would keep the old language after a switch.
 */
function actionButton(key, onClick, { soon } = {}) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "btn btn--outline btn--pill";
  btn.dataset.i18n = key;
  btn.textContent = t(key);

  if (soon) {
    // Handled by the capture-phase listener in soon.js, which swallows the
    // click — so a button carrying this can never also have a real handler.
    btn.dataset.soon = soon;
  } else {
    btn.addEventListener("click", () => onClick(btn));
  }

  return btn;
}

/** The row of actions under a finished answer.
 *
 * Takes the answer's *markdown*, not its rendered DOM: copying or saving
 * `body.textContent` would hand over text with the list markers, code fences
 * and link targets already stripped out by the renderer.
 */
function answerActions(markdown) {
  const row = document.createElement("div");
  row.className = "msg__actions";

  row.append(
    actionButton("saveToSources", async (btn) => {
      btn.disabled = true;
      try {
        await onSaveAnswer?.(markdown);
      } finally {
        btn.disabled = false;
      }
    }),
    actionButton("copyAnswer", () => onCopyAnswer?.(markdown)),
    actionButton("download", () => downloadMarkdown(markdown)),
    // No backend for these, so they stay marked.
    actionButton("helpful", null, { soon: "Feedback" }),
    actionButton("notHelpful", null, { soon: "Feedback" }),
  );

  return row;
}

/** Save the answer's markdown to a file.
 *
 * The first download in the app. Markdown rather than the rendered text so
 * tables, headings and fences survive; text/markdown rather than text/html
 * because nothing here should ever hand the browser a document to execute.
 */
function downloadMarkdown(markdown) {
  const stamp = new Date().toISOString().slice(0, 10);
  const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);

  const link = document.createElement("a");
  link.href = url;
  link.download = `answer-${stamp}.md`;
  link.click();

  // Freed on the next turn of the loop: revoking synchronously can cancel the
  // download in some browsers before it has read the blob.
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

/** Live scratchpad. Open while the model reasons, collapsed once it answers. */
function thinkingPanel() {
  const details = document.createElement("details");
  details.className = "thinking";
  details.open = true;

  const summary = document.createElement("summary");
  summary.textContent = t("thinking");
  summary.classList.add("busy");

  const body = document.createElement("div");
  body.className = "thinking__body md";

  details.append(summary, body);

  // The panel scrolls internally; keep the newest reasoning in view.
  const render = frameRenderer(body, {
    onRender: () => { body.scrollTop = body.scrollHeight; },
  });

  return { details, summary, body, render };
}

/** Progress for a complex question: one line per part, ticked as each is
 * answered, then folded away once the combined answer starts streaming.
 */
/** The "searching the web" line under an answer (see web_status.js).
 *
 * Live, it pulses while the search runs and settles on what was found; a
 * reloaded answer gets the settled line alone (`event` null). One per answer:
 * a complex question's parts are searched together.
 */
function webStatus(event = null) {
  const line = document.createElement("p");
  line.className = "web-status";
  line.setAttribute("role", "status");
  const set = (next) => {
    // The model's own query, never HTML.
    line.textContent = webStatusText(next, t);
    line.classList.toggle("is-searching", next?.status === "searching");
    line.classList.toggle("is-failed", Boolean(next?.failed));
  };
  set(event);
  return { line, set };
}

function researchPanel(queries) {
  const details = document.createElement("details");
  details.className = "research";
  details.open = true;

  const summary = document.createElement("summary");
  summary.textContent = `${t("researching")}…`;
  summary.classList.add("busy");

  const list = document.createElement("ol");
  list.className = "research__parts";
  const items = queries.map((query) => {
    const item = document.createElement("li");
    // The model's own words, never HTML.
    item.textContent = query;
    list.append(item);
    return item;
  });

  details.append(summary, list);

  return {
    details,
    done(index) { items[index]?.classList.add("is-done"); },
    writing() { summary.textContent = t("writingAnswer"); },
    fold() {
      details.open = false;
      summary.classList.remove("busy");
      summary.textContent = t("researchedParts").replace("{n}", String(items.length));
    },
  };
}

/** `plain` skips citations and the Save/Copy/Download row — for a `/memory`
 * reply, which is a confirmation rather than an answer (see `ask`'s own
 * `isCommand`, the equivalent for the live-streamed case).
 */
export function renderMessage(message, { plain = false } = {}) {
  const { body, wrap } = bubble(message.role === "user" ? "user" : "assistant");

  if (message.role === "user") {
    // The user's own words, shown exactly as typed.
    body.textContent = message.content;
  } else {
    body.classList.add("md");
    renderInto(body, message.content);
    if (!plain) {
      // The live "searching" line is not stored; web citations say it searched.
      if (usedWeb(message.citations)) wrap.insertBefore(webStatus().line, body);
      if (message.citations?.length) wrap.append(citationsBlock(message.citations));
      wrap.append(answerActions(message.content));
    }
  }
}

export async function loadHistory(chatId) {
  clear();

  if (!chatId) return;

  const { messages: turns } = await api.listMessages(chatId);
  turns.forEach(renderMessage);
  scrollToEnd();
}

function noteUngrounded(wrap) {
  const note = document.createElement("p");
  note.className = "muted";
  note.style.fontSize = "0.8rem";
  note.textContent = t("ungrounded");
  wrap.append(note);
}

function stoppedNote() {
  const note = document.createElement("p");
  note.className = "muted";
  note.style.fontSize = "0.8rem";
  note.dataset.i18n = "stopped";
  note.textContent = t("stopped");
  return note;
}

/** The microphone shown next to "You" on a spoken question. */
function spokenMark() {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "ico msg__spoken");
  svg.setAttribute("width", "12");
  svg.setAttribute("height", "12");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.8");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", "#i-mic");
  svg.append(use);
  return svg;
}

/** Send a question and stream the answer into a new bubble.
 *
 * `isCommand` marks a reply that isn't really an answer — `/memory`'s ack is
 * the only one today. It speaks the same meta/delta/done SSE frames a real
 * answer does (so nothing above this function has to know the difference),
 * but showing "answered from general knowledge" and a Save/Copy/Download row
 * under "Got it, I'll let you know..." would be actively misleading, so both
 * are skipped for it.
 */
export async function ask(chatId, text, { onDone, isCommand = false, image = null } = {}) {
  await answerTurn(
    text,
    (signal) => api.streamMessage(chatId, text, { signal, image: image?.dataUrl }),
    { onDone, isCommand, image },
  );
}

/** One question and its streamed answer, from any source of answer events.
 *
 * *openEvents(signal)* returns the async iterable of meta/delta/... events:
 * the SSE stream for a typed question, or a voice turn's frames from the
 * voice socket (voice.js). Aborting *controller* (the Stop button) ends it
 * with an AbortError either way, and the partial answer is kept.
 */
export async function answerTurn(
  text,
  openEvents,
  { onDone, isCommand = false, image = null, controller = new AbortController(), spoken = false } = {},
) {
  const question = bubble("user");
  question.body.textContent = text;
  if (spoken) {
    // A spoken question may be in either language, whatever the page's.
    question.body.dir = "auto";
    question.wrap.classList.add("msg--spoken");
    question.wrap.querySelector(".msg__role").append(spokenMark());
  }
  if (image) {
    // Shown in the bubble for this session only: the server keeps a caption
    // of the picture, not the picture, so a reload shows that note instead.
    const picture = document.createElement("img");
    picture.className = "msg__image";
    picture.src = image.dataUrl;
    picture.alt = image.name;
    question.body.prepend(picture);
  }

  const answer = bubble("assistant");
  answer.body.classList.add("md", "is-streaming");
  if (spoken) answer.body.dir = "auto";
  answer.body.textContent = "";

  // A new question is always worth following, whatever the reader was
  // doing when the previous answer finished.
  following = true;
  state.streaming = true;
  inFlight = controller;

  let grounded = false;
  let citations = [];
  let received = 0;
  let markdown = "";
  let thinking = null;
  let reasoning = "";
  let research = null;
  let web = null;

  // onRender, not a call after update(): see followEnd.
  const answerRender = frameRenderer(answer.body, { onRender: followEnd });

  try {
    for await (const event of openEvents(controller.signal)) {
      if (event.type === "step") {
        // Only complex questions send these: the plan, each part as it is
        // answered, then the start of the combined answer.
        if (event.phase === "plan") {
          research = researchPanel(event.sub_queries ?? []);
          answer.wrap.insertBefore(research.details, answer.body);
        } else if (event.phase === "part" && event.status === "done") {
          research?.done(event.index);
        } else if (event.phase === "synthesis") {
          research?.writing();
        } else if (event.phase === "web") {
          // The web search tool: announced while it runs, then what it found.
          if (!web) {
            web = webStatus(event);
            answer.wrap.insertBefore(web.line, answer.body);
          } else {
            web.set(event);
          }
        }
        followEnd();
      } else if (event.type === "meta") {
        grounded = event.grounded;
        citations = event.citations ?? [];
        // Sources are appended before the first token so the reader can see
        // what the answer is about to be based on.
        if (citations.length) answer.wrap.append(citationsBlock(citations));
        const memories = event.memories ?? [];
        if (memories.length) answer.wrap.append(memoryBlock(memories));
      } else if (event.type === "thinking") {
        // Created lazily: models that don't reason never show an empty panel.
        if (!thinking) {
          thinking = thinkingPanel();
          answer.wrap.insertBefore(thinking.details, answer.body);
        }
        reasoning += event.text;
        thinking.render.update(reasoning);
        followEnd();
      } else if (event.type === "delta") {
        received += 1;
        if (research && research.details.open) research.fold();
        // The answer has begun, so fold the scratchpad away.
        if (thinking && thinking.details.open) {
          thinking.render.flush();
          thinking.details.open = false;
          thinking.summary.classList.remove("busy");
          thinking.summary.textContent =
            `${t("thoughtFor")} ${reasoning.length} ${t("chars")}`;
        }
        markdown += event.text;
        // Re-render the whole answer rather than appending: a bold run or a
        // list only becomes recognisable once its closing syntax arrives.
        answerRender.update(markdown);
      } else if (event.type === "guardrail") {
        // A refused question (no answer at all) or a withheld passage (the
        // rest of the answer). Shown as its own block, and counted as text
        // received so Stop/Copy treat it like an answer; the server stores the
        // same refusal in the transcript.
        if (research && research.details.open) research.fold();
        markdown += (markdown ? "\n\n" : "") + event.message;
        answerRender.update(markdown);
        const note = document.createElement("p");
        note.className = "msg__guardrail";
        note.textContent = t("guardrailNote");
        answer.wrap.append(note);
        received += 1;
        grounded = true; // suppress the "answered from general knowledge" note
      } else if (event.type === "error") {
        answer.body.classList.add("msg__error");
        const note = document.createElement("p");
        note.textContent = event.detail;
        answer.body.append(note);
      }
    }

    if (!isCommand && !grounded && received) noteUngrounded(answer.wrap);
    if (!isCommand && received) answer.wrap.append(answerActions(markdown));
  } catch (error) {
    // Stop is a deliberate ending, not a failure: keep the partial answer and
    // give it the same action row a finished one gets. Painting it red, or
    // replacing it with "AbortError", would throw away text the reader asked
    // to keep.
    if (error.name === "AbortError") {
      if (received) {
        answer.wrap.append(stoppedNote());
        if (!isCommand) answer.wrap.append(answerActions(markdown));
      }
    } else {
      answer.body.classList.add("msg__error");
      answer.body.textContent = error.message;
    }
  } finally {
    inFlight = null;
    if (markdown) answerRender.flush();
    if (thinking) {
      thinking.render.flush();
      thinking.details.open = false;
    }
    answer.body.classList.remove("is-streaming");
    // Whatever was still marked as working has stopped, answered or not.
    for (const busy of answer.wrap.querySelectorAll(".busy")) busy.classList.remove("busy");
    state.streaming = false;
    scrollToEnd();
    onDone?.({ grounded });
  }
}
