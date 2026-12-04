// How the model picker matches a notebook's saved model to the catalogue.
//
//     node --test tests/frontend/*.test.mjs

import test from "node:test";
import assert from "node:assert/strict";

import { qualifyId, sourceOf, withOllamaTag } from "../../src/presentation/web/static/js/model_ids.js";

test("a bare Ollama name is the catalogue's local :latest", () => {
  assert.equal(qualifyId("nomic-embed-text"), "local/nomic-embed-text:latest");
  assert.equal(qualifyId("local/nomic-embed-text"), "local/nomic-embed-text:latest");
  assert.equal(qualifyId("cloud/gpt-oss"), "cloud/gpt-oss:latest");
});

test("a tagged Ollama name is left as it is", () => {
  assert.equal(qualifyId("gemma4:e4b"), "local/gemma4:e4b");
  assert.equal(qualifyId("cloud/gemma4:31b"), "cloud/gemma4:31b");
});

test("hosts without tags are never given one", () => {
  assert.equal(qualifyId("nvidia/meta/llama-3.2-11b-vision-instruct"), "nvidia/meta/llama-3.2-11b-vision-instruct");
  assert.equal(withOllamaTag("openrouter/qwen/qwen3-8b"), "openrouter/qwen/qwen3-8b");
});

test("an id with no known prefix is local", () => {
  assert.equal(sourceOf("gemma4:e4b"), "local");
  assert.equal(sourceOf("nvidia/meta/llama"), "nvidia");
});
