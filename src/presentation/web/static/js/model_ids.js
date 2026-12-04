// Model ids as the catalogue writes them: "<source>/<model>". Pure, so the
// tests can load it without a page.
//
//     node --test tests/frontend/*.test.mjs

/** Mirrors SOURCES in utils/model_ids.py. Order does not matter; being the
 *  single list does — the prefix regex, the name cleaner and the badge all
 *  read from here, so teaching the UI about a new source is one edit. */
export const SOURCES = ["local", "cloud", "nvidia", "openrouter", "anthropic", "google"];

export const QUALIFIED = new RegExp(`^(?:${SOURCES.join("|")})/`);
const SOURCE_PREFIX = new RegExp(`^(${SOURCES.join("|")})/`);

/** Which source an id names. Mirrors split_source: no known prefix is local. */
export const sourceOf = (id) => id.match(SOURCE_PREFIX)?.[1] ?? "local";

/** Ollama reads a name without a tag as ":latest", and lists it that way, so
 *  a notebook saved as "nomic-embed-text" is the catalogue's
 *  "local/nomic-embed-text:latest". Without this it was badged MISSING while
 *  in use. Only Ollama hosts (local, cloud) have tags. */
export const withOllamaTag = (id) => {
  const match = id.match(/^(local|cloud)\/(.+)$/);
  return match && !match[2].includes(":") ? `${id}:latest` : id;
};

/** Mirror of split_source in utils/model_ids.py: an id with no known prefix
 *  is local. Chats saved before there was a second host store a bare tag, and
 *  without this they would every one of them read "missing". */
export const qualifyId = (id) => withOllamaTag(QUALIFIED.test(id) ? id : `local/${id}`);
