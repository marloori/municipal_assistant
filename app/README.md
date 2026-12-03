# Municipal assistant: app

Python package (`src/municipal_assistant/`): the FastAPI backend, document ingestion, retrieval, the chat agent behind `POST /chat`, and their evaluation. The repository's `README.md` and `docs/` describe how to run and evaluate it; this file only maps the package.

All commands run from the **repository root**. The repository is one uv workspace (D-001, D-036): one `uv.lock` and one `.venv`, at the root, for the app, the dummy case service and every dev tool. Do not run uv from `app/`: there `uv sync` would install this package's dependencies only, and remove the rest.

The first terminal chat (`municipal-assistant`, `ChatService`, the OpenRouter client and its golden set) was removed on 1 Dec in favour of the agent (D-037); it is in the git history before that date.

## Layout

```
src/municipal_assistant/
  config.py      # settings: the only place that reads the environment
  serve.py       # `municipal-assistant-serve [--trace]`: the API
  tracing.py     # Phoenix / OpenTelemetry setup, one switch (docs/tracing.md)
  api/           # FastAPI app, routes, auth, request tracing
  agent/         # the chat agent: loop, tools, prompt, context budget, confirm flow
  ingestion/     # PDF extraction, OCR, chunking, embeddings, the Qdrant index
  retrieval/     # Qdrant search, optional reranking
  cases/         # client of the case service
  db/            # PostgreSQL: users, audit, notices
  acceptance/    # the Delivery Pack cases over HTTP (`python -m municipal_assistant.acceptance`)
  evaluation/    # retrieval eval, agent/RAG experiments (`municipal-assistant-agent-eval`)
  prompts/       # `PromptTemplate` (content-hash version) and the prompt changelog
```

Tests are in the root `tests/` (`uv run pytest`); lint and type-check with `uv run ruff check .` and `uv run ty check` (its scope is set in the root `pyproject.toml`).
