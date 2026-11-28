# CLAUDE.md

Guidance for Claude Code in this repository. Two people work on it, so follow these rules the same way on every machine.

## Project

Municipal assistant: a RAG chatbot over municipal documents (course project). A FastAPI app ingests PDFs (text extraction + OCR), chunks and indexes them in Qdrant, answers questions over the indexed corpus, keeps chat sessions in Postgres, and can open/look up citizen cases through an external case service (simulated locally by `dummy_cases/`).

The graded deliverable is the behaviour checked by `tests/acceptance/`.

## Repository map

```
compose.yaml            # app + Postgres + Qdrant + dummy_cases
.env.example            # every env var the stack needs (no real values)
context/                # READ-ONLY course material (Italian): lecture summaries + companion code
app/                    # the Python package (uv project, src layout)
  Dockerfile
  pyproject.toml, uv.lock
  src/municipal_assistant/
    main.py             # FastAPI app: /health, /documents, /chat
    config.py           # the single settings module (pydantic-settings, reads env/.env)
    tracing.py          # Phoenix/OpenTelemetry setup, enabled only by --trace
    cli.py              # terminal chat: `municipal-assistant [--trace] [-m MSG] [--stats]`
    assistant_output.py # output contract (answer, fields, urgency): validator + strict JSON schema
    prompts/            # prompt templates as .txt files + loader (version = content hash) + changelog.md
    evaluation/         # golden set (dataset.json), scorers, local + Phoenix-backed evaluation
    llm/                # OpenRouter Responses client (typed errors) + tiktoken counting
    ingestion/          # PDF text extraction, OCR fallback, chunking
    retrieval/          # Qdrant search
    chat/               # sessions, history, context budget, chat service, confirm/cancel flow
    cases_client/       # HTTP client for the case service (Bearer token)
    db/                 # Postgres models
    pytest.ini, app/ruff.toml   # test/lint config, run from app/
    tests/acceptance/   # the 6–8 graded HTTP cases
    tests/unit/         # no network: OpenAI SDK runs over an httpx2 MockTransport
    tests/smoke/        # live OpenRouter connection + smoke tests (marker `integration`)
data/corpus/            # Latentia PDFs used for testing
dummy_cases/            # fake /cases service, with a switch to return 503
infra/postgres/init.sql
infra/qdrant/config.yaml
```

Git lives at the repository root only. Do not run `git init` inside `app/` (uv may have created a nested `.git` there; remove it if so).

## Commands

Python is managed with **uv**. Never use `pip install` or edit dependencies in `pyproject.toml` by hand.

```bash
# dependencies (run from repo root)
uv sync --project app                 # install / update the venv from uv.lock
uv add --project app <pkg>            # runtime dependency
uv add --project app --dev <pkg>      # dev/test dependency

# run the API locally (outside Docker)
uv run --project app uvicorn municipal_assistant.main:app --reload   # TODO: confirm app object path/port

# full stack
cp .env.example .env                  # first time only, then fill in values
docker compose up --build             # app, postgres, qdrant, dummy_cases
docker compose down                   # add -v to also wipe Postgres/Qdrant volumes

# terminal chat (reads .env from the current directory: run from repo root)
uv run --project app municipal-assistant                     # interactive (/new, /history, /exit)
uv run --project app municipal-assistant -m "Ciao" -m "E poi?" --stats

# tracing: start Phoenix, then add --trace; UI at http://localhost:6006
uv run --project app phoenix serve
uv run --project app municipal-assistant --trace

<<<<<<< Updated upstream
<<<<<<< HEAD
# tests
uv run --project app pytest tests/unit
uv run --project app pytest tests/smoke -m integration   # live, paid OpenRouter calls; needs OPENAI_API_KEY
uv run --project app pytest tests/acceptance   # needs the stack up; TODO: base URL / env var used by the tests
uv run --project app pytest tests              # everything except `integration` (excluded by pytest.ini)

# lint / format / type-check (as in the course companion code)
uv run --project app ruff check .
uv run --project app ruff format --check .
uv run --project app ty check app/src tests
```

If `tests/` is later moved into `app/`, update the paths above in the same PR.

=======
# tests, lint, type-check: run from app/ (pytest.ini and ruff.toml live there)
cd app
uv run pytest tests/unit
uv run pytest tests/smoke -m integration   # live, paid OpenRouter calls; needs OPENAI_API_KEY
uv run pytest tests/acceptance             # needs the stack up; TODO: base URL / env var used by the tests
uv run pytest                              # everything except `integration` (excluded by pytest.ini)
uv run ruff check . && uv run ruff format --check .
uv run ty check src tests
```

>>>>>>> develop
=======
# tests, lint, type-check: run from app/ (pytest.ini and ruff.toml live there)
cd app
uv run pytest tests/unit
uv run pytest tests/smoke -m integration   # live, paid OpenRouter calls; needs OPENAI_API_KEY
uv run pytest tests/acceptance             # needs the stack up; TODO: base URL / env var used by the tests
uv run pytest                              # everything except `integration` (excluded by pytest.ini)
uv run ruff check . && uv run ruff format --check .
uv run ty check src tests
```

>>>>>>> Stashed changes
## Conventions

- **Python**: 3.12 (`app/.python-version`; `requires-python = ">=3.12"`). Full type hints on all public functions; prefer Pydantic models for request/response bodies and settings.
- **LLM calls**: go through `llm.client.LLMClient` (OpenRouter Responses API via the OpenAI SDK, created once). Always pass an explicit `max_output_tokens`; the chat output buffer and `MAX_OUTPUT_TOKENS` are the same value. `openai>=3` is built on `httpx2`, so test transports use `httpx2`.
- **Output contract**: every chat reply is the `assistant_output.py` JSON object (strict schema at the API, validated in code); only `answer` is shown to the citizen or stored in history. Change the schema and `validate_assistant_output` together.
- **Evaluation**: `evaluation/dataset.json` is a fixed snapshot. Never edit a case to make a run pass; a real change gets a new `version` and an `upload` (Phoenix versions it). Log prompt changes in `prompts/changelog.md`.
- **Context budget** (L7): instructions and the user request are never truncated; history drops whole oldest turns, or is summarised past `SUMMARY_TRIGGER_RATIO`; evidence chunks drop whole from the least relevant end.
- **FastAPI**: async endpoints; use async clients for I/O (Postgres, Qdrant, the case service). Do not block the event loop with sync calls (run CPU-heavy work such as OCR in a thread/process pool).
- **Configuration**: everything comes from environment variables, read in one settings module. When you add a variable, add it to `.env.example` with a placeholder and a short comment in the same change.
- **Secrets**: never hard-code tokens, passwords or API keys, never commit `.env`, never print secrets in logs. The case-service Bearer token is an env var.
- **Case service**: treat it as unreliable. Handle timeouts and 5xx (e.g. the 503 switch in `dummy_cases/`) explicitly and return a clear error to the user instead of crashing.
- **Chat flow**: actions with side effects (e.g. creating a case) go through the confirm/cancel step; never trigger them without explicit confirmation.
- Keep modules within their boundaries in the map above; `main.py` wires routes and should stay thin.
- Code, comments, identifiers and commit messages in English. User-facing chatbot replies: TODO (Italian?) confirm language.

## Course material (`context/`)

- `context/lectures` is **read-only**. Never edit, move, reformat or delete anything in it.
- It is in Italian. Consult it when deciding *how* to implement something (chunking, retrieval, prompting, evaluation, API patterns), because the course expects those patterns. Prefer the approach the lectures use over an alternative of your own, and mention which file you followed.
- Do not copy its companion code (located in `context/companion_code`) wholesale into `app/`; adapt it to this codebase's structure and conventions.

## Testing rules

- The acceptance tests are the grading target. Keep them passing.
- **Never weaken an acceptance test** to make it pass: no deleting, skipping, `xfail`, loosening assertions, or changing expected status codes/payloads. If a test looks wrong, stop and ask instead of editing it.
- Add or update unit tests for new logic in `tests/unit/`. Unit tests must not need the Docker stack; mock Qdrant, Postgres and the case service.
- Use `data/corpus/` PDFs for ingestion tests; do not add large binaries elsewhere.

## Teamwork

- Never commit directly to `main`. Use `develop` branch instead. One small, focused branch per change created from `develop` (`feat/...`, `fix/...`, `chore/...`), merged through a PR the other person can review.
- Before committing: run the unit tests, and the acceptance tests if the change touches endpoints, chat flow, ingestion or retrieval. Do not commit with failing tests.
- Commit `uv.lock` together with any dependency change. Commit `.env.example`, never `.env`.
- Do not rewrite shared history (no force-push to `main` or to a branch someone else is working on).
- Keep this file up to date when commands, structure or conventions change.
