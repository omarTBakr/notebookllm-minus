// Every call to the backend lives here, so no view module builds a URL.

/** The message a failed response carries.
 *
 * The API reports failures as {"detail": "..."} from a single handler, so one
 * unwrap covers every endpoint — including the streaming one, which used to
 * carry its own slightly different copy of this.
 */
async function detailOf(response) {
  try {
    const body = await response.json();
    if (body.detail) return body.detail;
  } catch { /* not JSON — fall through to the status line */ }

  return `${response.status} ${response.statusText}`;
}

/** The session is gone (signed out elsewhere, expired, account deleted):
 * nothing on this page can work, so go and sign in again, then come back. */
function signedOut(response) {
  if (response.status !== 401) return false;
  const here = window.location.pathname + window.location.search;
  window.location.replace(`/login?next=${encodeURIComponent(here)}`);
  return true;
}

async function request(path, options = {}) {
  const response = await fetch(path, options);

  if (!response.ok) {
    signedOut(response);
    const error = new Error(await detailOf(response));
    error.status = response.status;
    throw error;
  }

  return response.json();
}

const post = (body) => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

const put = (body) => ({
  method: "PUT",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

const patch = (body) => ({
  method: "PATCH",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const api = {
  // App-wide settings (the global guardrails switch): routes/chat/app_settings.py.
  appSettings: () => request("/chat/app-settings"),
  setAppSettings: (settings) => request("/chat/app-settings", put(settings)),
  health: () => request("/nlp/health"),

  // Which operations tools the Visualization view may frame, and where.
  visualization: () => request("/chat/visualization"),

  // --- the signed-in account ---
  me: () => request("/auth/me"),
  logout: () => request("/auth/logout", post({})),
  logoutAll: () => request("/auth/logout-all", post({})),
  changePassword: (current, next) =>
    request("/auth/password", post({ current_password: current, new_password: next })),
  renameUser: (userId, label) => request(`/chat/users/${userId}`, patch({ label })),

  // Cascades server-side: sessions, notebooks, documents, chunks and vectors
  // all go with the account, and every signed-in browser is signed out.
  deleteUser: (userId) => request(`/chat/users/${userId}`, { method: "DELETE" }),

  // --- notebooks (a notebook is a chat; sessions never surface) ---
  listNotebooks: (userId) => request(`/chat/users/${userId}/chats`),
  createNotebook: (userId, title, lang) =>
    request(`/chat/users/${userId}/chats`, post({ title, lang })),
  getNotebook: (chatId) => request(`/chat/chats/${chatId}`),

  // --- voice mode ---
  // The voices each language can be spoken in, and the defaults.
  voices: () => request("/chat/voices"),
  // The conversation socket; the session cookie rides along with it.
  voiceUrl: (chatId, lang = "auto") => {
    const scheme = window.location.protocol === "https:" ? "wss" : "ws";
    return `${scheme}://${window.location.host}/chat/chats/${chatId}/voice?lang=${encodeURIComponent(lang)}`;
  },
  renameNotebook: (chatId, title) => request(`/chat/chats/${chatId}`, patch({ title })),

  // --- sources ---
  listSources: (chatId) => request(`/chat/chats/${chatId}/assets`),

  // A URL rather than a request: the bytes go straight into <embed> for a
  // PDF, and only the text branch actually fetches.
  sourceContentUrl: (chatId, assetId) =>
    `/chat/chats/${chatId}/assets/${assetId}/content`,

  // Same route, ?download=1: the server switches Content-Disposition to
  // attachment with the source's real name, instead of inline with its id.
  sourceDownloadUrl: (chatId, assetId) =>
    `/chat/chats/${chatId}/assets/${assetId}/content?download=1`,

  // Where a chunk sits in its source, and the rectangles to highlight if any
  // were captured at ingest. Fetched on a citation click, not carried on the
  // citation itself — see routes/chat/_pages.py.
  // The picture an image chunk shows, cut out of its source, for a citation
  // thumbnail. size caps the longest side.
  chunkImageUrl: (chatId, assetId, chunkOrder, size = 160) =>
    `/chat/chats/${chatId}/assets/${assetId}/chunks/${chunkOrder}/image?size=${size}`,

  locateChunk: (chatId, assetId, chunkOrder) =>
    request(`/chat/chats/${chatId}/assets/${assetId}/chunks/${chunkOrder}/locate`),

  renameSource: (chatId, assetId, name) =>
    request(`/chat/chats/${chatId}/assets/${assetId}`, patch({ name })),

  deleteSource: (chatId, assetId) =>
    request(`/chat/chats/${chatId}/assets/${assetId}`, { method: "DELETE" }),

  selectSources: (chatId, excluded) =>
    request(`/chat/chats/${chatId}/sources`, patch({ excluded_assets: excluded })),
  // How far the in-flight upload for this notebook has got. Polled while
  // addSource is still outstanding, so it must stay cheap on the server.
  // taskId pins the answer to this upload's own run. Without it the endpoint
  // reports whatever is currently unfinished for the chat, which is the wrong
  // thing to watch when two uploads overlap.
  indexingProgress: (chatId, taskId = null) =>
    request(
      `/chat/chats/${chatId}/indexing` +
      (taskId ? `?task_id=${encodeURIComponent(taskId)}` : "")
    ),

  addSource: (chatId, file) => {
    const form = new FormData();
    form.append("file", file);
    // No Content-Type header: the browser must set the multipart boundary.
    return request(`/chat/chats/${chatId}/documents`, { method: "POST", body: form });
  },

  // A source from a link: an online PDF, an article, or a YouTube video. The
  // server fetches it and answers like addSource, so the same progress poll
  // follows it -- or with a 400 saying why the link cannot be used.
  addSourceUrl: (chatId, url) =>
    request(`/chat/chats/${chatId}/sources/url`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    }),

  // --- studio ---
  // A generation is started once and read many times: the set grows while the
  // task runs, so the browser re-reads rather than waiting for a result.
  // `language` writes the set in that language instead of the notebook's.
  generateArtifact: (chatId, kind, { language } = {}) =>
    request(`/chat/chats/${chatId}/studio/${kind}${language ? `?language=${encodeURIComponent(language)}` : ""}`, {
      method: "POST",
    }),

  readArtifact: (chatId, kind) => request(`/chat/chats/${chatId}/studio/${kind}`),

  // A file, not JSON: the finished slide deck as PowerPoint.
  // How slides look (themes, geometry, type sizes), shared with the .pptx.
  slideDesign: (chatId) => request(`/chat/chats/${chatId}/studio/slide_deck/themes`),

  downloadSlideDeck: async (chatId, theme = "") => {
    const query = theme ? `?theme=${encodeURIComponent(theme)}` : "";
    const response = await fetch(`/chat/chats/${chatId}/studio/slide_deck/pptx${query}`);
    if (!response.ok) {
      signedOut(response);
      const error = new Error(await detailOf(response));
      error.status = response.status;
      throw error;
    }
    const disposition = response.headers.get("Content-Disposition") ?? "";
    const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? "slide_deck.pptx";
    return { name, blob: await response.blob() };
  },

  // --- conversation ---
  listMessages: (chatId) => request(`/chat/chats/${chatId}/messages`),

  // The composer's memory button: up to 5 stored facts closest to `q`, the
  // current draft. Distinct from what every answer is silently personalised
  // with — this is a ranked, on-demand preview.
  searchMemory: (chatId, q) => request(`/chat/chats/${chatId}/memory?q=${encodeURIComponent(q)}`),

  // --- settings ---
  // `sources` narrows discovery to a comma-separated subset, so the picker can
  // ask for the cheap providers first and merge the slow ones in as they land.
  listModels: (probeEmbeddings = true, sources = null) =>
    request(
      `/chat/models?probe_embeddings=${probeEmbeddings}` +
      (sources ? `&sources=${encodeURIComponent(sources)}` : "")
    ),
  quickModels: () => request("/chat/models/quick"),
  setModels: (chatId, models) => request(`/chat/chats/${chatId}/models`, patch(models)),
  setSettings: (chatId, settings) => request(`/chat/chats/${chatId}/settings`, patch(settings)),

  // Streams the answer. fetch rather than EventSource because the question
  // belongs in a POST body and EventSource can only issue GETs.
  async *streamMessage(chatId, text, { signal, image } = {}) {
    // signal is what actually closes the connection when the reader presses
    // Stop. Breaking out of the for-await would end this generator but leave
    // the reader — and the socket — open, so the model would keep generating
    // into a response nobody is reading.
    const response = await fetch(`/chat/chats/${chatId}/message`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      // image: a data URL from the composer (attachment.js), or absent.
      body: JSON.stringify(image ? { text, image } : { text }),
      signal,
    });

    if (!response.ok) {
      signedOut(response);
      const error = new Error(await detailOf(response));
      error.status = response.status;
      throw error;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });

      // SSE frames are separated by a blank line. Keep the trailing partial
      // frame in the buffer until the rest of it arrives.
      const frames = buffer.split("\n\n");
      buffer = frames.pop();

      for (const frame of frames) {
        const line = frame.split("\n").find((l) => l.startsWith("data: "));
        if (line) yield JSON.parse(line.slice(6));
      }
    }
  },
};
