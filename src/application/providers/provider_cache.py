"""Builds and reuses provider clients per model.

The lifespan builds one chat client and one embedding client from ``.env``.
That is the right default, but it ties every conversation to the same two
models. This cache lets a chat name its own model and still share a connection
pool with every other chat using it, instead of constructing a client per
request and leaking pools.

Keyed on the qualified model id ("local/llama3.1:8b"), so switching a chat back
to a model already in use costs a dict lookup — and the same tag on two
different Ollama hosts stays two different clients.

The prefix also picks the *provider*: "nvidia/..." builds an NVIDIA client
even when GENERATION_BACKEND says ollama. That is what lets one notebook run
on a local model and the next on a hosted one, which a single global backend
setting could not express.
"""

from shared.utils import (
    OLLAMA_SOURCES,
    Settings,
    backend_for,
    default_chat_model,
    default_embedding_model,
    get_logger,
    host_for,
    split_source,
)

from .chatting import LLMChattingFactory, LLMChattingInterface
from .embedding import LLMEmbeddingFactory, LLMEmbeddingInterface
from .reranking import RerankerFactory, RerankerInterface
from .speech import SpeechFactory, SpeechInterface
from .websearch import WebSearchFactory, WebSearchInterface

logger = get_logger(__name__)


class ProviderCache:
    """One client per (kind, model), created on first use."""

    def __init__(self, settings: Settings) -> None:

        self.settings = settings

        self._chatting: dict[tuple[str, int | None, bool | None], LLMChattingInterface] = {}
        self._embedding: dict[tuple[str, int], LLMEmbeddingInterface] = {}
        self._reranker: RerankerInterface | None = None
        self._web_searches: dict[str, WebSearchInterface | None] = {}
        self._speech: SpeechInterface | None = None
        self._speech_built = False
        self._image_embedding = None

    def _for_source(self, source: str, backend_field: str, **overrides) -> Settings:
        """A copy of Settings describing *source* rather than .env's default.

        The backend comes from the id's prefix, and an Ollama host is resolved
        only for the sources that have one — asking host_for about a vendor
        prefix is a caller bug it will raise on.
        """
        update = {backend_field: backend_for(source), **overrides}

        if source in OLLAMA_SOURCES:
            update["OLLAMA_BASE_URL_OVERRIDE"] = host_for(self.settings, source)

        return self.settings.model_copy(update=update)

    # --- chatting -------------------------------------------------------------

    def chatting(
        self,
        model_id: str | None = None,
        num_ctx: int | None = None,
        thinking: bool | None = None,
    ) -> LLMChattingInterface:
        """The chat client for *model_id*, defaulting to GENERATION_MODEL_ID.

        *num_ctx* and *thinking* are part of the key for the same reason
        ``dimensions`` is on the embedding side: each changes what the client
        can be asked to do, so two callers wanting different settings must not
        share one. ``num_ctx`` reaches only Ollama — the hosted vendors size
        their own context — and ``thinking`` only the OpenAI-compatible ones.
        None means the model's own default for both.
        """

        # Qualified, never raw: an NVIDIA tag begins with its publisher, so
        # split_source would read "nvidia/nemotron-3-embed-1b" as source
        # nvidia plus tag nemotron-3-embed-1b and ask the vendor for a
        # model id that is one segment short of existing.
        resolved = model_id or default_chat_model(self.settings)

        cached = self._chatting.get((resolved, num_ctx, thinking))
        if cached is not None:
            return cached

        # A shallow copy of Settings with the model, its backend and its host
        # swapped: the factory reads every other knob (keys, temperature) from
        # it, so this overrides only what the id decides — and without the
        # provider classes learning that a chat can name a host or a vendor.
        source, tag = split_source(resolved)

        settings = self._for_source(
            source,
            "GENERATION_BACKEND",
            GENERATION_MODEL_ID=tag,
            OLLAMA_NUM_CTX=num_ctx,
            CHAT_THINKING_OVERRIDE=thinking,
        )

        client = LLMChattingFactory(settings).create()

        self._chatting[(resolved, num_ctx, thinking)] = client

        logger.info("Opened chat client for model %r (num_ctx=%s, thinking=%s)", resolved, num_ctx, thinking)

        return client

    # --- embedding ------------------------------------------------------------

    def embedding(self, model_id: str | None = None, dimensions: int | None = None) -> LLMEmbeddingInterface:
        """The embedding client for *model_id* at *dimensions*.

        Both are part of the key: the same model asked for a different width
        produces vectors that belong in a different collection, so they must
        not share a client whose ``embedding_size`` validates the result.
        """
        resolved = model_id or default_embedding_model(self.settings)
        size = dimensions or self.settings.EMBEDDING_MODEL_SIZE

        cached = self._embedding.get((resolved, size))
        if cached is not None:
            return cached

        source, tag = split_source(resolved)

        settings = self._for_source(
            source,
            "EMBEDDING_BACKEND",
            EMBEDDING_MODEL_ID=tag,
            EMBEDDING_MODEL_SIZE=size,
        )

        client = LLMEmbeddingFactory(settings).create()

        self._embedding[(resolved, size)] = client

        logger.info("Opened embedding client for model %r (%d dims)", resolved, size)

        return client

    # --- reranking ------------------------------------------------------------

    def reranker(self) -> RerankerInterface:
        """The one reranker, or a pass-through when RERANKER_ENABLED is off.

        One for the whole process rather than per model: it is a single
        service behind one URL, and every chat shares it.
        """
        if self._reranker is None:
            self._reranker = RerankerFactory(self.settings).create()
            logger.info("Opened reranker %s (%s)", type(self._reranker).__name__, self._reranker.model_id)

        return self._reranker

    # --- web search --------------------------------------------------------------

    def web_search(self, provider: str | None = None) -> WebSearchInterface | None:
        """The web search backend *provider* names (default: WEB_SEARCH_PROVIDER), or None when off.

        One client per engine, built on first use.
        """
        factory = WebSearchFactory(self.settings)
        name = (provider or factory.default()).strip().lower()
        if name not in self._web_searches:
            self._web_searches[name] = factory.create(name or None)
            if self._web_searches[name] is not None:
                logger.info("Opened web search %s", self._web_searches[name].name)

        return self._web_searches[name]

    def web_search_providers(self) -> list[str]:
        """The engines chat settings may choose between (empty while web search is off)."""
        return WebSearchFactory(self.settings).available()

    # --- speech (voice mode) ------------------------------------------------------

    def speech(self) -> SpeechInterface | None:
        """The one speech backend (SPEECH_PROVIDER), or None when voice mode is off."""
        if not self._speech_built:
            self._speech = SpeechFactory(self.settings).create()
            self._speech_built = True
            if self._speech is not None:
                logger.info("Opened speech %s at %s", self._speech.name, self.settings.SPEECH_URL)

        return self._speech

    # --- multimodal embedding ----------------------------------------------------

    def image_embedding(self):
        """The one multimodal embedder (IMAGE_EMBEDDING_*), or None when off.

        Global rather than per chat, like the reranker: every notebook's image
        collection is built with it, whatever text embedder the chat chose.
        """
        if not self.settings.MULTIMODAL_ENABLED:
            return None

        if self._image_embedding is None:
            from .embedding.image import ImageEmbeddingFactory

            self._image_embedding = ImageEmbeddingFactory(self.settings).create()
            logger.info(
                "Opened image embedder %s (%s, %d dims)",
                type(self._image_embedding).__name__,
                self._image_embedding.model_id,
                self._image_embedding.embedding_size,
            )

        return self._image_embedding

    # --- shutdown -------------------------------------------------------------

    async def aclose_all(self) -> None:
        """Close every pool this cache opened, isolating each failure."""

        for label, client in [
            *((f"chat:{k[0]}", v) for k, v in self._chatting.items()),
            *((f"embed:{k[0]}", v) for k, v in self._embedding.items()),
        ]:
            try:
                await client.aclose()
            except Exception as exc:
                logger.warning("Could not close %s cleanly: %s", label, exc)

        if self._image_embedding is not None:
            try:
                await self._image_embedding.aclose()
            except Exception as exc:
                logger.warning("Could not close the image embedder cleanly: %s", exc)
            self._image_embedding = None

        if self._reranker is not None:
            try:
                await self._reranker.aclose()
            except Exception as exc:
                logger.warning("Could not close the reranker cleanly: %s", exc)

        self._chatting.clear()
        self._embedding.clear()
        self._reranker = None
