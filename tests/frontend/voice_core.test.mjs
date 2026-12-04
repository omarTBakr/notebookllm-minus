// The browser-free parts of voice mode.
//
//     node --test tests/frontend/*.test.mjs

import test from "node:test";
import assert from "node:assert/strict";

import {
  downsampleTo16k,
  eventQueue,
  pcm16ToFloat32,
  scriptLang,
  statusAfter,
} from "../../src/presentation/web/static/js/voice_core.js";

test("48 kHz becomes 16 kHz, one sample in three, averaged", () => {
  const input = new Float32Array([0.3, 0.3, 0.3, -0.6, -0.6, -0.6]);
  const out = downsampleTo16k(input, 48000);
  assert.equal(out.length, 2);
  assert.ok(Math.abs(out[0] - 0.3 * 0x7fff) < 2);
  assert.ok(Math.abs(out[1] + 0.6 * 0x8000) < 2);
});

test("44.1 kHz resamples to the right length and clips out-of-range samples", () => {
  const input = new Float32Array(44100).fill(2);
  const out = downsampleTo16k(input, 44100);
  assert.ok(Math.abs(out.length - 16000) <= 1);
  assert.equal(out[0], 0x7fff);
});

test("16-bit little-endian PCM decodes to floats", () => {
  const bytes = new Int16Array([0, 16384, -32768]).buffer;
  assert.deepEqual(Array.from(pcm16ToFloat32(bytes)), [0, 0.5, -1]);
});

test("an odd trailing byte is ignored", () => {
  assert.equal(pcm16ToFloat32(new Uint8Array([0, 64, 7]).buffer).length, 1);
});

test("the event queue yields what was pushed, then ends on close", async () => {
  const queue = eventQueue();
  queue.push({ type: "meta" });
  setTimeout(() => { queue.push({ type: "delta", text: "hi" }); queue.close(); }, 5);
  const seen = [];
  for await (const event of queue) seen.push(event.type);
  assert.deepEqual(seen, ["meta", "delta"]);
});

test("aborting the signal ends the queue with an AbortError, like a stopped fetch", async () => {
  const controller = new AbortController();
  const queue = eventQueue(controller.signal);
  queue.push({ type: "delta", text: "partial" });
  setTimeout(() => controller.abort(), 5);
  const seen = [];
  await assert.rejects(async () => {
    for await (const event of queue) seen.push(event.type);
  }, { name: "AbortError" });
  assert.deepEqual(seen, ["delta"]);
});

test("the voice bar follows the conversation", () => {
  let status = "connecting";
  const steps = [
    ["ready", "listening"],
    ["speech_start", "hearing"],
    ["user", "thinking"],
    ["audio", "speaking"],
    ["turn_end", "speaking"],
  ];
  for (const [type, expected] of steps) {
    status = statusAfter(status, { type });
    assert.equal(status, expected, type);
  }
  assert.equal(statusAfter("speaking", { type: "speech_start" }), "hearing");
  assert.equal(statusAfter("hearing", { type: "interrupted" }), "hearing");
  assert.equal(statusAfter("thinking", { type: "interrupted" }), "listening");
});

test("an answer is read in the language of its script", () => {
  assert.equal(scriptLang("الدراجة الكهربائية هي دراجة [1]."), "ar");
  assert.equal(scriptLang("An e-bike is a bicycle with a motor [1]."), "en");
  assert.equal(scriptLang("ما معنى RAG هنا؟"), "ar");
  assert.equal(scriptLang("123"), "en");
});

// --- the orb ---

import { orbFrame, rms } from "../../src/presentation/web/static/js/voice_core.js";

test("rms of silence is 0 and of a full-scale square wave is 1", () => {
  assert.equal(rms(new Float32Array(10)), 0);
  assert.equal(rms(new Float32Array([1, -1, 1, -1])), 1);
  assert.equal(rms(null), 0);
});

test("the orb is blue for you and violet for the model", () => {
  assert.equal(orbFrame("hearing", 0.1, 0).hue, 212);
  assert.equal(orbFrame("speaking", 0, 0.1).hue, 272);
  assert.equal(orbFrame("thinking", 0, 0).hue, 272);
  assert.ok(orbFrame("connecting", 0, 0).sat < 20);
});

test("it follows the voice of whoever is talking, not the other one", () => {
  let you = { level: 0 };
  let model = { level: 0 };
  for (let i = 0; i < 20; i += 1) {
    you = orbFrame("hearing", 0.2, 0.9, you);
    model = orbFrame("hearing", 0, 0.9, model);
  }
  assert.ok(you.radius > 0.85, "grows with your voice");
  assert.ok(model.radius < 0.63, "the model's level is ignored while you talk");
});

test("it rises fast and falls slowly", () => {
  const up = orbFrame("speaking", 0, 0.25, { level: 0 });
  const down = orbFrame("speaking", 0, 0, { level: 1 });
  assert.ok(up.level - 0 > 1 - down.level, "attack is quicker than release");
});

test("thinking breathes; with reduced motion only the voice moves it, gently", () => {
  const a = orbFrame("thinking", 0, 0, { level: 0 }, 0.7);
  const b = orbFrame("thinking", 0, 0, { level: 0 }, 2.1);
  assert.notEqual(a.radius, b.radius);
  assert.equal(orbFrame("thinking", 0, 0, { level: 0 }, 0.7, true).radius, 0.62, "no breathing");
  const loud = orbFrame("speaking", 0, 0.9, { level: 0.5 }, 1.3, true);
  const moving = orbFrame("speaking", 0, 0.9, { level: 0.5 }, 1.3, false);
  assert.ok(loud.radius > 0.62 && loud.radius < moving.radius, "still follows the voice, more gently");
  assert.equal(loud.wobble, 0);
});

test("the clouds inside swirl faster with the voice, and barely at all with reduced motion", () => {
  const quiet = orbFrame("speaking", 0, 0, { level: 0 });
  const loud = orbFrame("speaking", 0, 0.25, { level: 0.9 });
  assert.ok(loud.flow > quiet.flow);
  assert.ok(orbFrame("thinking", 0, 0).flow > quiet.flow, "thinking churns");
  assert.equal(orbFrame("listening", 0, 0, { level: 0 }, 0, true).flow, 0);
});

import { formatClock, statusAfter as statusNext, transcriptShift } from "../../src/presentation/web/static/js/voice_core.js";

test("a speech service still loading shows as warming, then listening once ready", () => {
  assert.equal(statusNext("connecting", { type: "warming" }), "warming");
  assert.equal(statusNext("warming", { type: "ready" }), "listening");
});

test("the transcript keeps the last line of the other speaker above the current one", () => {
  let lines = { previous: null, current: null };
  lines = transcriptShift(lines, "What is", "you");
  lines = transcriptShift(lines, "What is this about?", "you");
  assert.deepEqual(lines, { previous: null, current: { who: "you", text: "What is this about?" } });
  lines = transcriptShift(lines, "It is about bees.", "model");
  assert.deepEqual(lines.previous, { who: "you", text: "What is this about?" });
  lines = transcriptShift(lines, "Mostly in Cairo.", "model");
  assert.equal(lines.previous.who, "you", "the model's next sentence replaces its own line");
  lines = transcriptShift(lines, "", "you");
  assert.deepEqual(lines, { previous: { who: "you", text: "What is this about?" }, current: null });
});

test("the session clock reads mm:ss, and h:mm:ss past an hour", () => {
  assert.equal(formatClock(0), "00:00");
  assert.equal(formatClock(75_400), "01:15");
  assert.equal(formatClock(3_723_000), "1:02:03");
  assert.equal(formatClock(-5), "00:00");
});
