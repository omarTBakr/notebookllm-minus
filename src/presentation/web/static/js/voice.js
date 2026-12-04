// Voice mode: a spoken conversation with the notebook, shown as an orb over the chat.
//
// The microphone is captured by an AudioWorklet (voice_worklet.js), resampled
// to 16 kHz and streamed to WS /chat/chats/{id}/voice. The server sends the
// live transcript, each utterance as a stored question, the answer as the
// chat's usual events, and each spoken sentence as an "audio" frame followed
// by binary PCM.
//
// The orb stands for both sides: blue and pulsing with your voice while you
// talk, violet and pulsing with the model's while it answers, breathing while
// it thinks. Under it, a caption shows the words being said.
//
// Every turn still lands in the chat as ordinary bubbles (chat.js answerTurn),
// hidden under the orb. Writing mode ends the voice session and uncovers the
// chat: the whole conversation is there, and typing carries on in the same
// thread. The microphone button brings the voice back.
//
// Barge-in: when the server hears speech it says "speech_start"; playback
// stops at once here, and the server stops the answer.

import { api } from "./api.js";
import { answerTurn } from "./chat.js";
import { chatModels, prettyModel } from "./settings.js";
import { t } from "./i18n.js";
import {
  downsampleTo16k,
  eventQueue,
  formatClock,
  orbFrame,
  pcm16ToFloat32,
  rms,
  statusAfter,
  transcriptShift,
} from "./voice_core.js";
import { $ } from "./dom.js";

const PREFS_KEY = "notebookllm.voice";
const CLOSE_VOICE_OFF = 4503;

const prefs = loadPrefs();

let socket = null;
let audio = null;      // { ctx, stream, source, node, sink, micLevel, outLevel }
let player = null;
let turn = null;       // { queue, controller }
let status = "off";
let mode = "off";      // off | voice | writing
let dropAudio = false; // after barge-in, until the next sentence's header
let catalog = null;
let warnedSpeech = false;
let hooks = {};
let frame = 0;         // the orb's animation frame
let orb = { level: 0 };
let starting = false;  // the microphone is opening
let muted = false;     // the microphone is not sent while muted
let lines = { previous: null, current: null }; // the transcript under the orb
let clock = 0;         // the session timer's interval
let shownHue = null;   // the backdrop glow's hue, last written

function loadPrefs() {
  // model: "" = the notebook's own chat model, else a qualified id.
  const fallback = { lang: "auto", voices: {}, bargeIn: true, model: "" };
  try {
    return { ...fallback, ...JSON.parse(localStorage.getItem(PREFS_KEY) || "{}") };
  } catch {
    return fallback;
  }
}

function savePrefs() {
  localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
}

export const isVoiceActive = () => socket !== null;

// --- playback ------------------------------------------------------------------

/** Spoken sentences, played back to back as they arrive, through *output*. */
class Player {
  constructor(ctx, output) {
    this.ctx = ctx;
    this.output = output;
    this.rate = 22050;
    this.next = 0;
    this.sources = new Set();
    this.onIdle = null;
  }

  enqueue(buffer) {
    const samples = pcm16ToFloat32(buffer);
    if (!samples.length) return;
    const clip = this.ctx.createBuffer(1, samples.length, this.rate);
    clip.copyToChannel(samples, 0);
    const source = this.ctx.createBufferSource();
    source.buffer = clip;
    source.connect(this.output);
    const at = Math.max(this.ctx.currentTime + 0.03, this.next);
    source.start(at);
    this.next = at + clip.duration;
    this.sources.add(source);
    source.onended = () => {
      this.sources.delete(source);
      if (!this.sources.size) this.onIdle?.();
    };
  }

  get playing() {
    return this.sources.size > 0;
  }

  stop() {
    for (const source of this.sources) {
      source.onended = null;
      try { source.stop(); } catch { /* already ended */ }
    }
    this.sources.clear();
    this.next = 0;
  }
}

// --- the orb ---------------------------------------------------------------------

const stillMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

function level(analyser) {
  if (!analyser) return 0;
  const samples = new Float32Array(analyser.fftSize);
  analyser.getFloatTimeDomainData(samples);
  return rms(samples);
}

// The clouds that drift inside the orb: where each orbits, how big and how bright.
const CLOUDS = [
  { orbit: 0.42, speed: 0.9, phase: 0.0, size: 0.6, light: 97, alpha: 0.7 },
  { orbit: 0.5, speed: -0.7, phase: 2.1, size: 0.55, light: 92, alpha: 0.5 },
  { orbit: 0.35, speed: 1.3, phase: 4.0, size: 0.42, light: 99, alpha: 0.6 },
  { orbit: 0.55, speed: 0.5, phase: 5.3, size: 0.8, light: 58, alpha: 0.6 },
  { orbit: 0.28, speed: -1.1, phase: 1.2, size: 0.35, light: 100, alpha: 0.5 },
];

let flow = 0; // how far the clouds have swirled
let shown = null; // the colour on screen, eased toward the state's colour
let lastTime = 0;

/**
 * Draw one frame: a sphere of soft clouds that drift and swirl inside it.
 * Size, swirl speed, colour and edge follow orbFrame; the colour eases between
 * blue (you) and violet (the model) rather than jumping.
 */
function drawOrb(time) {
  const canvas = $("voice-orb");
  if (!canvas) return;
  const size = canvas.clientWidth;
  const scale = window.devicePixelRatio || 1;
  // Both sides: a canvas starts at 300x150, so at exactly 300 px wide a
  // width-only check never set the height and the orb was drawn as an egg.
  const side = Math.round(size * scale);
  if (canvas.width !== side || canvas.height !== side) {
    canvas.width = side;
    canvas.height = side;
  }
  const still = stillMotion();
  orb = orbFrame(status, level(audio?.micLevel), level(audio?.outLevel), orb, time, still);
  // For anyone checking the orb follows the voice (and for tests in a browser).
  canvas.dataset.radius = orb.radius.toFixed(3);
  canvas.dataset.hue = String(orb.hue);

  const dt = Math.min(0.1, Math.max(0, time - lastTime));
  lastTime = time;
  flow += dt * orb.flow;
  shown ??= { hue: orb.hue, sat: orb.sat };
  shown.hue += (orb.hue - shown.hue) * 0.06;
  shown.sat += (orb.sat - shown.sat) * 0.06;
  const { hue, sat } = shown;
  const rounded = Math.round(hue);
  if (rounded !== shownHue) {
    shownHue = rounded;
    $("voice-stage").style.setProperty("--voice-hue", String(rounded));
  }

  const ctx = canvas.getContext("2d");
  const c = canvas.width / 2;
  const r = c * 0.84 * (0.8 + 0.42 * (orb.radius - 0.62));
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  // The glow behind it.
  const halo = ctx.createRadialGradient(c, c, r * 0.8, c, c, c);
  halo.addColorStop(0, `hsla(${hue}, ${sat}%, 65%, ${0.18 + 0.3 * orb.glow})`);
  halo.addColorStop(1, `hsla(${hue}, ${sat}%, 65%, 0)`);
  ctx.fillStyle = halo;
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  // The outline: a circle whose edge swells softly with the voice.
  ctx.save();
  ctx.beginPath();
  const points = 96;
  for (let i = 0; i <= points; i += 1) {
    const a = (i / points) * Math.PI * 2;
    const ripple = 1 + orb.wobble * 0.5 * (Math.sin(a * 3 + time * 2.4) + Math.sin(a * 2 - time * 1.7));
    const x = c + Math.cos(a) * r * ripple;
    const y = c + Math.sin(a) * r * ripple;
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  }
  ctx.closePath();
  ctx.clip();

  // Sky: light at the top, deeper toward the bottom.
  const sky = ctx.createLinearGradient(c, c - r, c, c + r);
  sky.addColorStop(0, `hsl(${hue - 14}, ${sat}%, 86%)`);
  sky.addColorStop(0.55, `hsl(${hue}, ${sat}%, 62%)`);
  sky.addColorStop(1, `hsl(${hue + 10}, ${Math.min(100, sat + 10)}%, 44%)`);
  ctx.fillStyle = sky;
  ctx.fillRect(c - r * 1.2, c - r * 1.2, r * 2.4, r * 2.4);

  // Clouds, drifting on their own orbits and lightening what they pass over.
  ctx.globalCompositeOperation = "screen";
  for (const cloud of CLOUDS) {
    const angle = cloud.phase + flow * cloud.speed;
    const x = c + Math.cos(angle) * r * cloud.orbit;
    const y = c + Math.sin(angle * 1.3) * r * cloud.orbit * 0.8;
    const size = r * cloud.size * (1 + 0.25 * orb.level);
    const puff = ctx.createRadialGradient(x, y, 0, x, y, size);
    const tone = cloud.light >= 90 ? `${hue - 20}, ${Math.round(sat * 0.5)}%, ${cloud.light}%` : `${hue + 25}, ${sat}%, ${cloud.light}%`;
    puff.addColorStop(0, `hsla(${tone}, ${cloud.alpha})`);
    puff.addColorStop(0.5, `hsla(${tone}, ${cloud.alpha * 0.45})`);
    puff.addColorStop(1, `hsla(${tone}, 0)`);
    ctx.fillStyle = puff;
    ctx.fillRect(x - size, y - size, size * 2, size * 2);
  }
  ctx.globalCompositeOperation = "source-over";

  // Shading: darker toward the lower edge, so it reads as a sphere.
  const shade = ctx.createRadialGradient(c - r * 0.25, c - r * 0.3, r * 0.2, c, c, r * 1.05);
  shade.addColorStop(0, "rgba(255,255,255,0)");
  shade.addColorStop(0.75, "rgba(255,255,255,0)");
  shade.addColorStop(1, `hsla(${hue + 15}, ${sat}%, 25%, 0.35)`);
  ctx.fillStyle = shade;
  ctx.fillRect(c - r * 1.2, c - r * 1.2, r * 2.4, r * 2.4);

  // A soft highlight near the top.
  const gloss = ctx.createRadialGradient(c - r * 0.3, c - r * 0.45, 0, c - r * 0.3, c - r * 0.45, r * 0.55);
  gloss.addColorStop(0, "rgba(255,255,255,0.4)");
  gloss.addColorStop(1, "rgba(255,255,255,0)");
  ctx.fillStyle = gloss;
  ctx.fillRect(c - r * 1.2, c - r * 1.2, r * 2.4, r * 2.4);
  ctx.restore();
}

function animate() {
  cancelAnimationFrame(frame);
  const tick = (now) => {
    drawOrb(now / 1000);
    frame = requestAnimationFrame(tick);
  };
  frame = requestAnimationFrame(tick);
}

// --- the stage -----------------------------------------------------------------------

function paintStatus(next) {
  status = next;
  // Muted shows as such while it would otherwise be listening for you.
  const shown = muted && (status === "listening" || status === "hearing") ? "muted" : status;
  $("voice-stage").dataset.status = shown;
  $("voice-status").textContent = t(`voice_${shown}`);
}

/** The words being said under the orb: yours (blue) or the model's (violet),
 * with the other side's last line faded above. */
function caption(text, who) {
  lines = transcriptShift(lines, text.length > 220 ? `…${text.slice(-220)}` : text, who);
  for (const [id, line] of [["voice-line-previous", lines.previous], ["voice-line-current", lines.current]]) {
    const element = $(id);
    element.hidden = !line;
    element.textContent = line?.text ?? "";
    if (line) element.dataset.who = line.who;
  }
}

/** The header: the notebook's name and how many sources it answers from. */
function paintHeader() {
  const where = hooks.context?.() ?? {};
  $("voice-title").textContent = where.title || "";
  const count = where.sources ?? 0;
  $("voice-sources").textContent = count === 1 ? t("voiceSourceOne") : count ? t("voiceSourceCount").replace("{n}", String(count)) : "";
}

function startClock() {
  clearInterval(clock);
  const started = Date.now();
  const element = $("voice-clock");
  element.hidden = false;
  element.title = t("voiceSessionTime");
  const tick = () => { element.textContent = formatClock(Date.now() - started); };
  tick();
  clock = setInterval(tick, 1000);
}

function stopClock() {
  clearInterval(clock);
  clock = 0;
  $("voice-clock").hidden = true;
}

/** Starter questions, until the conversation has a first turn. */
function showStarters(visible) {
  $("voice-starters").hidden = !visible;
}

function paintMute() {
  const button = $("voice-mute");
  button.setAttribute("aria-pressed", String(muted));
  const label = t(muted ? "voiceUnmute" : "voiceMute");
  button.title = label;
  button.setAttribute("aria-label", label);
  button.querySelector("use")?.setAttribute("href", muted ? "#i-mic-off" : "#i-mic");
  paintStatus(status);
}

/** Mute the microphone: nothing is sent while muted. (The server's own
 * "muted" config means "do not speak answers", which is not this.) */
function setMuted(next) {
  muted = next;
  paintMute();
}

function paintMode() {
  const stage = $("voice-stage");
  stage.hidden = mode !== "voice";
  const button = $("btn-voice");
  button.classList.toggle("is-active", mode === "voice");
  button.classList.toggle("is-writing", mode === "writing");
  button.setAttribute("aria-pressed", String(mode === "voice"));
  const label = t(mode === "writing" ? "voiceBackToVoice" : "voiceTalk");
  button.title = label;
  button.setAttribute("aria-label", label);
}

function voiceOptions(select, lang) {
  const voices = (catalog?.voices ?? []).filter((voice) => voice.lang === lang);
  const chosen = prefs.voices[lang] || catalog?.defaults?.[lang];
  select.replaceChildren(
    ...voices.map((voice) => {
      const option = document.createElement("option");
      option.value = voice.id;
      option.textContent = voice.slow_on_cpu ? `${voice.label} (${t("voiceSlow")})` : voice.label;
      option.title = voice.description;
      option.selected = voice.id === chosen;
      return option;
    }),
  );
  select.disabled = !voices.length;
}

/** The voice model picker: the notebook's own model first, then every chat model on offer. */
function paintModels() {
  const select = $("voice-model");
  const own = hooks.context?.()?.model;
  const first = document.createElement("option");
  first.value = "";
  first.textContent = own ? `${t("voiceModelNotebook")} (${prettyModel(own)})` : t("voiceModelNotebook");
  const models = chatModels();
  const options = models.map((model) => {
    const option = document.createElement("option");
    option.value = model.id;
    option.textContent = `${prettyModel(model.id)} · ${model.id.split("/")[0]}`;
    return option;
  });
  // A choice from an earlier visit stays listed even before discovery finds it.
  if (prefs.model && !models.some((model) => model.id === prefs.model)) {
    const kept = document.createElement("option");
    kept.value = prefs.model;
    kept.textContent = prettyModel(prefs.model);
    options.unshift(kept);
  }
  select.replaceChildren(first, ...options);
  select.value = prefs.model || "";
}

async function loadVoices() {
  if (!catalog) {
    try {
      catalog = await api.voices();
    } catch {
      return;
    }
  }
  voiceOptions($("voice-ar"), "ar");
  voiceOptions($("voice-en"), "en");
}

function sendConfig(extra = {}) {
  if (socket?.readyState !== WebSocket.OPEN) return;
  socket.send(JSON.stringify({ type: "config", voices: prefs.voices, model: prefs.model || "", ...extra }));
}

// --- the socket ---------------------------------------------------------------

function onFrame(message) {
  paintStatus(statusAfter(status, message));

  switch (message.type) {
    case "ready":
      startClock();
      break;
    case "speech_start":
      // Barge-in: stop talking the moment the person does.
      player?.stop();
      dropAudio = true;
      caption("", "you");
      break;
    case "partial":
      caption(message.text, "you");
      break;
    case "user":
      caption(message.text, "you");
      showStarters(false);
      startTurn(message.text);
      break;
    case "meta":
      showStarters(false);
      turn?.queue.push(message);
      break;
    case "delta":
    case "thinking":
    case "step":
    case "guardrail":
    case "error":
      turn?.queue.push(message);
      break;
    case "done":
      turn?.queue.push(message);
      turn?.queue.close();
      break;
    case "audio":
      dropAudio = false;
      if (player) player.rate = message.sample_rate;
      caption(message.text, "model");
      break;
    case "interrupted":
      player?.stop();
      turn?.queue.abort();
      turn = null;
      break;
    case "turn_end":
      turn = null;
      if (!player?.playing) paintStatus("listening");
      break;
    case "speech_error":
      if (!warnedSpeech) hooks.toast?.(t("voiceSpeechError"));
      warnedSpeech = true;
      break;
    default:
      break;
  }
}

function startTurn(text) {
  turn?.queue.close();
  const controller = new AbortController();
  const queue = eventQueue(controller.signal);
  turn = { queue, controller };
  // Stop mid-answer interrupts the spoken answer too.
  controller.signal.addEventListener("abort", () => {
    player?.stop();
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "interrupt" }));
  });
  hooks.onTurnStart?.();
  answerTurn(text, () => queue, {
    controller,
    spoken: true,
    onDone: () => hooks.onTurnEnd?.(),
  });
}

function sendAudio(samples) {
  if (socket?.readyState !== WebSocket.OPEN || !audio) return;
  // Without barge-in, the microphone is deaf while the answer plays, so the
  // speakers cannot interrupt their own answer.
  if (!prefs.bargeIn && player?.playing) return;
  if (muted) return;
  socket.send(downsampleTo16k(samples, audio.ctx.sampleRate).buffer);
}

/** Start the spoken conversation for *chatId*: microphone, socket, orb. */
export async function startVoice(chatId) {
  if (socket || starting || !chatId) return;
  starting = true;
  // The stage shows at once, before the microphone opens: a click that
  // seemed to do nothing for a second was half of "it takes ages to connect".
  mode = "voice";
  muted = false;
  lines = { previous: null, current: null };
  caption("", "you");
  paintHeader();
  paintMute();
  paintMode();
  paintStatus("opening");
  showStarters(false);
  orb = { level: 0 };
  animate();

  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
  } catch {
    starting = false;
    hooks.toast?.(t("voiceMicDenied"));
    cancelAnimationFrame(frame);
    status = "off";
    mode = "off";
    paintMode();
    return;
  }

  const ctx = new AudioContext();
  // Started from a click, so this is allowed; a context left suspended would
  // never play (or finish) a sentence.
  await ctx.resume();
  await ctx.audioWorklet.addModule("/static/js/voice_worklet.js");
  const source = ctx.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(ctx, "mic-capture");
  // A silent sink keeps the worklet pulled without playing the microphone back.
  const sink = ctx.createGain();
  sink.gain.value = 0;
  source.connect(node).connect(sink).connect(ctx.destination);
  // The orb's two levels: the microphone, and the model's voice on its way out.
  const micLevel = ctx.createAnalyser();
  micLevel.fftSize = 1024;
  source.connect(micLevel);
  const output = ctx.createGain();
  const outLevel = ctx.createAnalyser();
  outLevel.fftSize = 1024;
  output.connect(outLevel);
  output.connect(ctx.destination);
  audio = { ctx, stream, source, node, sink, micLevel, outLevel };
  player = new Player(ctx, output);
  player.onIdle = () => { if (!turn && status === "speaking") paintStatus("listening"); };

  starting = false;
  if (mode !== "voice") {
    // Ended (or switched to writing) while the microphone was opening.
    stream.getTracks().forEach((track) => track.stop());
    ctx.close();
    audio = null;
    player = null;
    return;
  }
  paintStatus("connecting");
  paintModels();
  showStarters(true);
  warnedSpeech = false;
  loadVoices();

  const mine = new WebSocket(api.voiceUrl(chatId, prefs.lang));
  socket = mine;
  socket.binaryType = "arraybuffer";
  socket.onopen = () => sendConfig();
  socket.onmessage = (message) => {
    if (typeof message.data !== "string") {
      if (!dropAudio) player?.enqueue(message.data);
      return;
    }
    onFrame(JSON.parse(message.data));
  };
  socket.onclose = (event) => {
    // A socket from an earlier session, closing late, must not end this one.
    if (socket !== mine) return;
    if (event.code === CLOSE_VOICE_OFF) hooks.toast?.(t("voiceUnavailable"));
    else if (event.code !== 1000) hooks.toast?.(t("voiceLost"));
    teardown();
    mode = "off";
    paintMode();
  };
  node.port.onmessage = (message) => sendAudio(message.data);
}

/** Close the session: the answer being spoken is cut, and kept as text. */
function stopSession() {
  if (!socket) return;
  turn?.controller.abort();
  const closing = socket;
  socket = null;
  try { closing.close(1000); } catch { /* already closing */ }
  teardown();
}

function teardown() {
  socket = null;
  turn?.queue.abort();
  turn = null;
  player?.stop();
  player = null;
  cancelAnimationFrame(frame);
  if (audio) {
    audio.node.port.onmessage = null;
    audio.stream.getTracks().forEach((track) => track.stop());
    audio.ctx.close();
    audio = null;
  }
  status = "off";
  stopClock();
  showStarters(false);
  hooks.onTurnEnd?.();
}

/** Writing mode: the voice stops, the chat shows the whole conversation, typing goes on. */
export function enterWritingMode() {
  stopSession();
  mode = "writing";
  paintMode();
  hooks.onWriting?.();
}

/** End the conversation, back to the plain chat. */
export function stopVoice() {
  stopSession();
  cancelAnimationFrame(frame);
  mode = "off";
  paintMode();
}

/** The mic button and the Studio Audio card: start (or go back to) the spoken conversation. */
export function openVoice() {
  if (mode === "voice" && (socket || starting)) return;
  startVoice(hooks.chatId?.());
}

/** A question typed while the voice session is open: answered aloud, like an utterance. */
export function voiceAsk(text) {
  if (socket?.readyState !== WebSocket.OPEN) return false;
  socket.send(JSON.stringify({ type: "ask", text }));
  return true;
}

/** Show the microphone only where the server has voice mode set up. */
export function paintVoiceAvailability(notebook) {
  const available = Boolean(notebook?.voice_available);
  $("btn-voice").hidden = !available;
  if (!available) stopVoice();
  else preloadVoice();
}

let preloaded = false;

/** Fetch what a session needs before the first click: the voice catalog (which
 * also opens the app's speech client) and the worklet, into the cache. */
function preloadVoice() {
  if (preloaded) return;
  preloaded = true;
  loadVoices();
  fetch("/static/js/voice_worklet.js").catch(() => {});
}

/** Wire the microphone button and the stage. *given*: toast, chatId, context ({title, sources}),
 * onTurnStart, onTurnEnd, onWriting. */
export function bindVoice(given) {
  hooks = given;

  $("btn-voice").addEventListener("click", openVoice);
  $("voice-end").addEventListener("click", stopVoice);
  $("voice-write").addEventListener("click", enterWritingMode);
  $("voice-mute").addEventListener("click", () => setMuted(!muted));
  for (const starter of document.querySelectorAll(".voice-starter")) {
    starter.addEventListener("click", () => {
      if (voiceAsk(starter.textContent.trim())) showStarters(false);
    });
  }

  const model = $("voice-model");
  model.addEventListener("change", () => {
    prefs.model = model.value;
    savePrefs();
    sendConfig();
  });
  // Models are discovered in the background: list them afresh when the menu opens.
  document.querySelector(".voice-stage__menu")?.addEventListener("toggle", (event) => {
    if (event.target.open) paintModels();
  });

  const lang = $("voice-lang");
  lang.value = prefs.lang;
  lang.addEventListener("change", () => {
    prefs.lang = lang.value;
    savePrefs();
    sendConfig({ lang: prefs.lang });
  });

  for (const code of ["ar", "en"]) {
    $(`voice-${code}`).addEventListener("change", (event) => {
      prefs.voices[code] = event.target.value;
      savePrefs();
      sendConfig();
    });
  }

  const bargeIn = $("voice-barge-in");
  bargeIn.checked = prefs.bargeIn;
  bargeIn.addEventListener("change", () => {
    prefs.bargeIn = bargeIn.checked;
    savePrefs();
  });
}
