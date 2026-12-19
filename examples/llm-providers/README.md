# LLM and embedding providers

Incident Intelligence works offline with its built-in **mock** chat model and mock
embedder. The mock writes a clearly labelled placeholder report, and its search is
keyword-level. For real analysis, copy one of these snippets into your `.env`.
Chat models are called through LangChain (`langchain-groq`, `langchain-google-genai`,
`langchain-ollama`; ADR 0019):

| File | What | Cost |
|---|---|---|
| [`groq.env`](groq.env) | Groq | Free tier, with per-minute limits |
| [`gemini.env`](gemini.env) | Google Gemini | Free tier, with limits |
| [`ollama.env`](ollama.env) | Ollama on your machine, both the model and the embedder | Free; nothing leaves your machine |

Then:

```bash
docker compose up -d                                        # the containers read .env again
docker compose exec backend python -m app.scripts.try_llm   # one test call with a small synthetic incident
```

`try_llm` checks the answer against the report format, and prints the
result, the tokens used and the attempts. The call is recorded in `llm_calls`
(and traced to LangSmith when `LANGSMITH_TRACING=true`).

**Changing the embedder** (only `ollama.env` does) needs a rebuilt search
index:

```bash
docker compose exec backend python -m app.scripts.reembed --start
docker compose exec backend python -m app.scripts.embed_incidents
```

The old index keeps answering until the new one is ready.

## Settings to re-tune with a real embedder

The relevance thresholds' defaults are tuned for the mock embedder. With a
real one, scores are on a different scale. Look at the `score` values
that `POST /api/knowledge/search` returns (try it at
<http://localhost:8000/docs>), then adjust:

- `RAG_MIN_SCORE` and `RAG_MIN_KEYWORD_COVERAGE`: knowledge answers.
- `INVESTIGATION_RAG_MIN_SCORE`: passages added to an investigation.
- `SIMILAR_INCIDENTS_MIN_SCORE` and `INVESTIGATION_SIMILAR_MIN_SCORE`: similar past incidents.

Each is explained in [`.env.example`](../../.env.example).

## Good to know

- **Only redacted text is sent.** Redaction always runs first (see [../redaction](../redaction)).
- **Keys stay on the backend.** They are never sent to the browser. Never commit `.env`.
- **Groq has no embeddings API**, so with Groq keep the mock embedder or use Ollama for embeddings. Gemini's OpenAI-compatible endpoint has embeddings too, but they haven't been tested here.
- **Rate limits** (HTTP 429), server errors and timeouts are retried with exponential backoff (`LLM_MAX_RETRIES`). With `LLM_FALLBACK_PROVIDER` and `LLM_FALLBACK_MODEL` set (for example a local Ollama), a second model answers when the first one keeps failing. A failed investigation step can be retried from the UI.
- **Structured output.** The model gets the report schema as a tool (Groq) or a JSON schema (Gemini, Ollama). If yours handles another method better, set `LLM_STRUCTURED_OUTPUT` (`function_calling`, `json_schema` or `json_mode`). A report that doesn't match the schema is repaired once, then the step fails with a clear error.
