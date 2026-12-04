// The parts of voice mode that need no browser: resampling the microphone,
// decoding the spoken PCM, the queue a voice turn's events flow through, and
// what the voice bar says. Kept apart from voice.js so node can test them.

export const TARGET_RATE = 16000;

/** Float samples at *inRate* to 16 kHz 16-bit PCM, averaging each window
 * (a crude low-pass, enough for speech: Whisper hears up to 8 kHz anyway). */
export function downsampleTo16k(samples, inRate) {
  const ratio = inRate / TARGET_RATE;
  const length = Math.floor(samples.length / ratio);
  const out = new Int16Array(length);
  for (let i = 0; i < length; i += 1) {
    const start = Math.floor(i * ratio);
    const end = Math.max(start + 1, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end && j < samples.length; j += 1) sum += samples[j];
    const value = Math.max(-1, Math.min(1, sum / (end - start)));
    out[i] = value < 0 ? value * 0x8000 : value * 0x7fff;
  }
  return out;
}

/** Little-endian 16-bit PCM bytes to floats in [-1, 1). */
export function pcm16ToFloat32(buffer) {
  const view = new DataView(buffer);
  const out = new Float32Array(Math.floor(buffer.byteLength / 2));
  for (let i = 0; i < out.length; i += 1) out[i] = view.getInt16(i * 2, true) / 0x8000;
  return out;
}

function abortError() {
  const error = new Error("interrupted");
  error.name = "AbortError";
  return error;
}

/** An async iterable fed by push(): a voice turn's answer events, consumed by
 * chat.js exactly like the SSE stream of a typed question. Aborting *signal*
 * ends it with an AbortError, as a stopped fetch does. */
export function eventQueue(signal) {
  const items = [];
  let wake = null;
  let closed = false;
  let failure = null;
  const poke = () => { wake?.(); wake = null; };

  signal?.addEventListener("abort", () => { failure = abortError(); poke(); });

  return {
    push(event) { if (!closed) { items.push(event); poke(); } },
    close() { closed = true; poke(); },
    abort() { failure = abortError(); poke(); },
    async *[Symbol.asyncIterator]() {
      while (true) {
        if (items.length) { yield items.shift(); continue; }
        if (failure) throw failure;
        if (closed) return;
        await new Promise((resolve) => { wake = resolve; });
      }
    },
  };
}

/** What the voice bar shows after *frame* arrives, given what it showed. */
export function statusAfter(status, frame) {
  switch (frame.type) {
    case "warming": return "warming";
    case "ready": return "listening";
    case "speech_start": return "hearing";
    case "partial": return "hearing";
    case "discarded": return "listening";
    case "user": return "thinking";
    case "audio": return "speaking";
    case "interrupted": return status === "hearing" ? "hearing" : "listening";
    case "turn_end": return status === "speaking" ? "speaking" : "listening";
    default: return status;
  }
}

/** "ar" or "en" for a piece of text, by which script most of its letters are in
 * (the same rule as the server's script_lang). */
export function scriptLang(text) {
  const arabic = (text.match(/[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]/g) || []).length;
  const latin = (text.match(/[A-Za-z]/g) || []).length;
  return arabic && arabic >= latin ? "ar" : "en";
}

// --- the orb ----------------------------------------------------------------------

/** Root-mean-square level of float samples, 0..1. */
export function rms(samples) {
  if (!samples?.length) return 0;
  let sum = 0;
  for (let i = 0; i < samples.length; i += 1) sum += samples[i] * samples[i];
  return Math.sqrt(sum / samples.length);
}

// Who the orb stands for in each state: blue is you, violet is the model.
const ORB_LOOK = {
  opening: { hue: 220, sat: 8 },
  connecting: { hue: 220, sat: 8 },
  warming: { hue: 220, sat: 20 },
  muted: { hue: 220, sat: 6 },
  listening: { hue: 212, sat: 75 },
  hearing: { hue: 212, sat: 85 },
  thinking: { hue: 272, sat: 60 },
  speaking: { hue: 272, sat: 80 },
};

const ATTACK = 0.35;
const RELEASE = 0.08;

/** One frame of the orb.
 *
 * *mic* and *out* are the microphone's and the model's voice levels (RMS).
 * The orb follows your voice while you talk (and, more quietly, while it
 * listens), the model's while it speaks, and breathes slowly while it thinks.
 * Levels rise fast and fall slowly, so it pulses rather than flickers.
 * *previous* is the last frame (its `level` is what is smoothed); *time* is
 * in seconds. With *still* (prefers-reduced-motion) the idle breathing and the
 * rippling edge go, but the orb still grows, more gently, with whoever is
 * talking: that is the feedback voice mode exists to give, not decoration.
 */
export function orbFrame(status, mic, out, previous = { level: 0 }, time = 0, still = false) {
  const look = ORB_LOOK[status] ?? ORB_LOOK.connecting;
  const source = status === "speaking" ? out : status === "hearing" ? mic : status === "listening" ? mic * 0.5 : 0;
  // Speech RMS rarely passes ~0.25, so it is scaled up to fill the range.
  const target = Math.min(1, source * 4);
  const rate = target > previous.level ? ATTACK : RELEASE;
  const level = previous.level + (target - previous.level) * rate;
  let breath = 0;
  if (!still && status === "thinking") breath = 0.06 * Math.sin(time * 2.2);
  else if (!still && status === "listening") breath = 0.025 * Math.sin(time * 1.2);
  return {
    level,
    hue: look.hue,
    sat: look.sat,
    radius: 0.62 + (still ? 0.15 : 0.3) * level + breath,
    glow: 0.25 + 0.6 * level + (status === "thinking" ? 0.15 : 0),
    wobble: still ? 0 : 0.08 * level,
    // How fast the clouds inside the orb swirl: a slow drift at rest, quicker
    // with the voice and while it thinks. Reduced motion: only the voice moves them.
    flow: still ? 0.15 * level : 0.25 + 1.6 * level + (status === "thinking" ? 0.6 : 0),
  };
}

// --- the stage ------------------------------------------------------------------

/**
 * The two transcript lines under the orb after *text* from *who* ("you" or
 * "model"). The same speaker updates the current line (a partial growing, the
 * next sentence of an answer); a new speaker moves it up and drops the oldest.
 * Empty text clears the current line but keeps the previous one.
 */
export function transcriptShift(lines, text, who) {
  const current = lines.current;
  if (!text) return { previous: lines.previous, current: null };
  if (current && current.who === who) return { previous: lines.previous, current: { who, text } };
  return { previous: current ?? lines.previous, current: { who, text } };
}

/** A session timer: 0 -> "00:00", 75 s -> "01:15", an hour on -> "1:02:03". */
export function formatClock(ms) {
  const total = Math.max(0, Math.floor(ms / 1000));
  const two = (n) => String(n).padStart(2, "0");
  const hours = Math.floor(total / 3600);
  const rest = `${two(Math.floor((total % 3600) / 60))}:${two(total % 60)}`;
  return hours ? `${hours}:${rest}` : rest;
}
