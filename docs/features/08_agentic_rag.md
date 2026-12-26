# Grounded chat and agentic answering

## What it does

Answers a question from the notebook's own sources, with citations, streamed token by token. A
notebook with no sources is an ordinary assistant on the same endpoint. Every grounded question
is planned first, and a complex one is researched part by part.

## How it works

`src/application/services/rag/ChatService.py` (`answer_stream`) and `QueryPlanner.py`.

1. **Guard the question** if guardrails are on ([guardrails](10_guardrails.md)).
2. **Fold in memory**: the user's stored `/memory` facts closest to the question
   ([memory](11_memory.md)).
3. **Plan.** One structured call classifies the question (`chitchat`, `simple`, `complex`),
   rewrites it to stand alone without the chat history, and lists the retrieval queries.
4. **Retrieve and rerank.** Each query is searched by meaning and by words
   ([hybrid search](06_embeddings_and_vector_stores.md)) and fetches a wider pool; the reranker keeps the best `top_k`
   ([reranking](09_reranking.md)). When the planner wrote the queries in the other script (an
   Arabic question planned as English queries, or the reverse), `QueryPlanner.search_queries`
   adds the user's own question beside them, so passages in the question's language are found
   too; a complex question does this per part. `nomic-embed-text` barely matches
   across languages; the example settings now use `bge-m3`, which reads both. Picture hits and linked partners join here
   ([multimodal](14_multimodal_retrieval.md)).
5. **Answer.**
   - `chitchat` skips retrieval and answers as plain chat.
   - `simple` answers in one streamed pass over the numbered documents.
   - `complex` is split into up to `AGENTIC_MAX_SUB_QUERIES` parts. Each part is retrieved,
     reranked and answered with its own citations, in parallel; then one streamed answer combines
     the parts with the original question. The documents are numbered once across all parts, so
     a citation means the same thing everywhere. The UI ticks the parts off as they finish.
   - **A vision model also sees the pages.** The PDF pages the passages came from are drawn and
     attached, up to `PAGE_IMAGES_PER_ANSWER`, so a chart or a table is read as printed. See
     [multimodal](14_multimodal_retrieval.md).
   - **The answer's language is named in the request.** When the question is plainly Arabic or
     English, the line just before the closing "Response:" / "Answer:" says so ("Write your
     answer in Arabic."), in the plain-chat, grounded and synthesis prompts alike
     (`services/rag/answer_language.py`, prompts `rag.answer_in_ar` / `rag.answer_in_en`). The
     general rule alone ("the language of the user's latest message") lost to an English
     history: gemma3:4b answered an Arabic question after ten English turns in English 4 times
     out of 4, and 0 out of 4 with the line. The same line in the system prompt did not help. A
     Latin-script question with accented letters (French, Spanish) gets no line.

The stream is newline-delimited events: `meta` first (grounded flag and citations, so sources
paint before the first token), `step` for a complex question's progress, `thinking` and `delta`
pieces, a `guardrail` event in place of withheld text, then `done`. Only the deltas are stored.

```mermaid
sequenceDiagram
    autonumber
    participant U as Browser
    participant R as POST /chat/chats/{id}/message
    participant CC as ChatService
    participant V as Vector store
    participant L as Chat model

    U->>R: { text, image? }
    R->>R: read history (before storing the question,<br/>or it arrives in context twice)
    R->>R: caption an attached picture;<br/>store user turn (text + the caption, never the pixels)
    R->>CC: answer_stream(question, history, lang)
    CC->>V: collection has points?
    alt has documents
        V-->>CC: passages + metadata
        V-->>CC: pictures (project_<id>__img), by text or by the attached picture
        CC->>CC: rerank passages and captions together
        CC->>CC: add each hit's linked partner (its figure / its text)
        CC->>CC: rag prompt + numbered documents<br/>(+ the pictures, for a vision model)
    else no documents
        CC->>CC: plain chat prompt
    end
    CC-->>U: meta { grounded, citations }
    CC->>L: stream
    loop while generating
        L-->>CC: thinking / content pieces
        CC-->>U: thinking · delta
    end
    CC-->>U: done
    R->>R: store assistant turn (answer only)
```

A picture hit carries its caption as text, so the reranker scores passages and captions on one
scale and they compete for the same `top_k`; without a reranker the passages keep `top_k` and
up to `IMAGE_TOP_K` pictures follow. Linked partners come after that, never in place of a
ranked hit, and are capped per answer. In the prompt a partner's heading says which document
it belongs with (`## Document 4 (belongs with Document 2)`). Whether the chat's model can look
at the pictures is read from the catalogue the model picker uses (Ollama's `vision`
capability, OpenRouter's image input, NVIDIA's vision-named models, Claude and Gemini) and
cached; a model without vision gets the captions only.

`chat_id` **is** the `project_id`, so a notebook is its own document space and reuses the
ingestion path unchanged. Vector point ids are `uuid5(asset_id + chunk_order)` — stable
across re-processing, so re-indexing overwrites in place instead of orphaning vectors.

## Settings

| Setting | Does what |
| --- | --- |
| `AGENTIC_RAG_ENABLED` | plan every grounded question; off restores single-pass retrieval on the raw question |
| `AGENTIC_MAX_SUB_QUERIES` | parts a complex question may be split into |
| `AGENTIC_SUBANSWER_MAX_TOKENS` | cap on one part's answer, thinking included (default 4096: at 800 a local reasoning model spent it all thinking and returned nothing) |
| `CHAT_NUM_CTX` | Ollama context window of the answer and planner clients (default 16384; Ollama's own 4096 does not hold a grounded prompt) |
| `RETRIEVAL_TOP_K` / `RETRIEVAL_MIN_SCORE` | passages that reach the prompt, and the floor they must clear |
| `HYBRID_SEARCH_ENABLED` / `HYBRID_CANDIDATES` | search by words beside search by meaning, and how deep each list goes before they are joined |
| `PAGE_IMAGES_PER_ANSWER` | whole PDF pages shown to a vision model with an answer (default 5; 0 sends none) |
| `CHAT_HISTORY_LIMIT` | prior turns sent as context |

## API

```bash
curl -N -X POST localhost:8000/chat/chats/$CHAT/message \
     -H 'content-type: application/json' -d '{"text": "what does it say about X?"}'
```

| Method | Path | |
| --- | --- | --- |
| `POST` | `/chat/chats/{chat_id}/message` | ask a question; streams events. `image` attaches a picture, `asset_ids` limits this one question to some sources, `use_history: false` answers it as the first |
| `GET` | `/chat/chats/{chat_id}/messages` | transcript |

## Tests

`tests/chatting/test_agentic_rag.py`, `test_citations.py`, `tests/api/test_messages.py`.

## Diagrams

[Chat: guardrails → plan → rerank → parts → synthesis](../../software_engineering/3_sequence_diagrams/chat_agentic_rag.png) · [use cases](../../software_engineering/2_use_case_diagrams/chat.png) ·
[application services](../../software_engineering/4_class_diagrams/services.png) · [whole system](../../software_engineering/3_sequence_diagrams/system_overview.png)

## Known limits

- The planner is one more model call before the first token.
- **It says "not found" too often.** On 655 test questions whose answer is in the PDF, Gemma 4 said
  it was not there 36% of the time. See [evaluation](17_evaluation_and_load_testing.md).
- The plan also carries `web` and `web_query`, the web search tool's decision. With web search on Always, each part gets its own web pages. On Auto, every part does when the plan says the question needs the web, and otherwise only the parts the notebook found nothing for: [web-search grounding](18_web_search_grounding.md).
