# Project status and where to resume

**Updated: 2026-11-28 (Saturday). Release: Friday 4 December 2026.**

This file is the entry point for a new conversation: read it after `CLAUDE.md`. The day-by-day history is in `docs/journal/`, and the reasons behind each choice are in `docs/decisions.md` (D-001 to D-021).

## Where we are

| Step | State |
| --- | --- |
| 0 Setup | done |
| 1 Corpus audit (safety checks) | done: 12/12 clean, policy D-007 |
| 2 Ingestion and API (2a extraction, 2b OCR, 2c chunks and Qdrant, 2d API) | done: 12/12 PDFs `201 ready` over HTTP |
| 3 Retrieval evaluation | done: bge-m3 hybrid, k=10, recall@10 96.9 %; gate `--check --min-recall 0.95` (D-014 to D-016) |
| 3b Guardrail and admin quarantine review | P1, after Step 3 |
| 4 PostgreSQL: users, roles, audit log, login, admin endpoints | done: store (D-017) and UI API with sessions, roles, admin and audit (D-018) |
| 5 Dummy case service | done: `dummy_cases/`, contract tests, arm64 image (D-019); branch `step-5-dummy-cases` |
| 6 Chat agent and `POST /chat` | not started; unassigned |
| 7 Frontend | UI done against a mock; to be wired to the real API after Steps 4 and 6 |
| 8 Acceptance runner | runner done (D-020): 8 cases + smoke check; NO-GO until `/chat` exists (Step 6) |
| 9 Docker arm64 and runbook | app image, compose service and runbook done (D-021); Spark run pending |
| 9b Streamlit back-office | P1; proposed for Lorenzo |

Tests: 429 passing (`uv run pytest`). Local baseline commit `7b6ad55` on `main` (26 Nov), covering Steps 0–2, the frontend and the docs. Steps 3–4 are on `step-4-postgres`, pushed for review as `review/steps-0-4` (see the integration section below). Step 5 is on `step-5-dummy-cases` (pushed as `review/step-5-dummy-cases`); Step 8 is on `step-8-acceptance` (pushed as `review/step-8-acceptance`); Step 9 is on `step-9-docker`, branched from it.

## How to resume (commands, from `D:\fusionlab`)

```
docker compose up -d qdrant postgres
uv run python -m dummy_cases   # dummy case service on 127.0.0.1:8001, or: docker compose up -d dummy_cases
uv run uvicorn --factory municipal_assistant.api.app:create_app --host 127.0.0.1 --port 8000
uv run python -m municipal_assistant.ingestion.ingest_corpus data/corpus --app-url http://127.0.0.1:8000
uv run pytest ; uv run ruff check . ; uv run ty check
```

**State of the services.**

- Qdrant holds the 12 documents in the application's collection `chunks__bge-m3`, re-ingested over HTTP on 26 Nov.
  - The old `chunks__qwen3-embedding-0-6b` is no longer used and can be deleted.
  - The `eval__*` collections are evaluation copies, rebuilt automatically.
- `.env` now sets `EMBEDDING_MODEL=bge-m3`, `POSTGRES_HOST=127.0.0.1` and random `SEED_*_PASSWORD` values for the development users.
- PostgreSQL (`public` schema) holds the tables of D-017 and the development users `admin`, `helpdesk`, `100001`–`100003`. Recreate them with `python -m municipal_assistant.db.manage seed-dev`.
- Ollama serves `bge-m3` (in use) and, for the comparisons:
  - `qwen3-embedding:0.6b`;
  - `qwen3-embedding:4b`, `4b-fp16` and `8b-q8_0`.
- The OCR models are in `models/ocr/`. The reranker models from the experiment are in `models/rerank/` (git-ignored, not shipped).

## Step 3, retrieval evaluation: done

- **Chosen** (D-016, the defaults in `config.py`, pinned by a test):
  - bge-m3, no query instruction;
  - hybrid with RRF k=60 and equal weights, fused in `rrf_fuse` (deterministic, D-015);
  - 40 candidates per branch, k=10, chunks of 350 tokens, no reranker.
- **Measured** on the re-ingested index:
  - recall@5 89.0 %, recall@10 96.9 %, complete@10 95.3 %, MRR 0.841;
  - canaries pass; total p95 93 ms in development.
- **How to rerun:**
  - `uv run python -m municipal_assistant.evaluation.retrieval_eval [--experiment all]` regenerates `docs/retrieval-eval.md`. The reranker experiment needs `uv sync --group rerank`.
  - Gate: `--check --min-recall 0.95`.
- **Golden set** `tests/eval/retrieval/v1/golden.json` (50 queries, reviewed). The labels are (document, page, terms), so they survive any change of chunking.
- **Out of reach for retrieval:** the repair target-times table (Q17 `emergency-24h`, P13). The agent should search a second time when a first answer points to another category (Step 6).

## Step 4: done

- **4a** (D-017):
  - `infra/postgres/init.sql`: idempotent; the audit log is append-only.
  - `db/`: `connection`, `users`, `audit`, `manage`, plus `memory` for the tests.
- **4b** (D-018):
  - `/api/auth/login|logout|me` with a signed session cookie. The role and the active flag are re-read on every request.
  - 5 failed logins per username in 15 minutes give 429.
  - `/api/admin/users`, `/api/admin/audit`.
  - Role checks on the document endpoints.
  - `X-Request-ID` on every response, shared with the audit records.
  - `/health` covers PostgreSQL.
- **Verified on the real stack:** the seeded users, every role, an outage of PostgreSQL (`/health` 503 in 2 s, contract upload still 201 in 3 s, login 503) and its recovery.
- **Hardening still open:**
  - a least-privilege database role for the app;
  - `SESSION_COOKIE_SECURE=true` if the UI is ever served over HTTPS.

## Step 5, dummy case service: done (28 Nov)

- `dummy_cases/` is a second uv workspace member, with its own Dockerfile and README (D-019).
- Five seed cases cover every status. References change at every reset unless `DUMMY_CASES_REFERENCE_START` is set.
- Test controls (token required):
  - `POST /_test/reset`;
  - `POST /_test/outage` with `unavailable` (503), `slow` (stores the write, then replies late) or `none`.
- 80 tests. The arm64 image builds in about 22 s and was checked in a container.
- **For Step 6:** trim the title, report and note before showing the proposal, because the service stores trimmed text. Rely on status codes only, not on error bodies.

## Step 9, app image and release runbook: done up to the Spark run (28 Nov)

- `app/Dockerfile` bakes in the OCR models, verified by SHA-256, and builds for arm64 (325 MB). Compose has an `app` service with explicit variables (no seed passwords) and image tags for rollback (D-021).
- **Start here for release day:** `docs/release-runbook.md`. It covers vLLM commands, the `.env` table, smoke and acceptance runs, the retrieval gate in a container, go/no-go and rollback.
- Rehearsal in compose from an empty index: 12/12 PDFs `201 ready` in 67 s, 134 chunks, retrieval gate passed.
- **Still open:**
  - a run on the Spark itself (arm64, vLLM, memory shares);
  - the chat model (Step 6);
  - the NGC tag.

## Step 8, acceptance runner: done as far as possible without `/chat` (28 Nov)

- Run it with `uv run python -m municipal_assistant.acceptance --app-url http://127.0.0.1:8000 --model-config "..."`. The app, the dummy and Ollama must be up.
- Cases are in `tests/acceptance/cases/v1/` and results in `tests/acceptance/results/` (git-ignored). Read `tests/acceptance/README.md` and `rubric.md`.
- Today's result: 12/12 uploads pass; every chat step answers 405; gate 1 pass, gates 2 and 3 not evaluated; **NO-GO**.
- **The Step 6 duties these cases test** are listed in D-020, under "What Step 6 must do". Hand them to whoever builds the chat.

## Integration with Lorenzo's repository (the meeting on 27 Nov did not happen)

- **Start from `docs/integration-brief.md`.** It covers the state of both sides, the overlaps to resolve, open questions, proposed owners and the merge sequence.
- **Lorenzo's `feat/multi-turn-chat` on 28 Nov:**
  - one trace per conversation in Phoenix;
  - a chat evaluation harness: 10 Workshop 2 cases on field extraction and urgency, with Phoenix experiments;
  - a JSON output contract (`answer`, `fields`, `urgency_level`).

  Three points to raise with him:
  - neither of his branches contains our work;
  - his branch's `CLAUDE.md` has committed merge-conflict markers (lines 72–111);
  - his golden set does not measure the release gates (citations, "cannot verify", confirm flow), and his schema has no citations.
- This work is pushed to `github.com/marloori/municipal_assistant` as the review branch `review/steps-0-4`, a copy of the local `step-4-postgres`. Its history is unrelated to his `develop`; the local remote is `origin`.
- **PostgreSQL ownership and contract:** read the handover notes at the end of `docs/journal/2026-11-26.md` before touching the database. They say who does what (a proposal until CLAUDE.md is updated), what must stay intact for sign-in, roles and the audit log, and how to add chat history.
- **The owner wants every conversation stored**, to see what a real product would produce. Design it in Step 6: retention, admin-only access, no tokens in the text, citizen letters still never stored.

## Next steps (to agree with the owner)

- **Step 6** is the critical path: it turns the acceptance cases green, and it decides the chat model for the runbook.
- **A rehearsal on the Spark** as soon as there is access (`docs/release-runbook.md`).
- **Then, P1:** the Streamlit back-office, starting from the pages on our own data. The Phoenix page waits until Lorenzo's span schema settles.
- **Step 6** (unassigned): the chat agent.
  - `search_policies` = `Retriever(index, embedder, RetrievalConfig.from_settings(settings))`.
  - Citations come from the hits' `document_id` and `page`; mind the table chunks that span pages (below).
  - The agent abstains on its own judgement: a similarity threshold cannot separate the unanswerable queries (D-014).
- **On release day:**
  - `EMBEDDING_MODEL=BAAI/bge-m3` on vLLM; check the exact `vllm serve` flags for an embedding model;
  - ingest from empty, then `retrieval_eval --check --min-recall 0.95` against the hosted endpoints.

## Open items to keep in mind

- **Chunking weaknesses seen in Step 3.** Measured as minor and not fixed (D-016):
  - Phone directory: the out-of-hours hours ("From 5 pm to 8 am on weekdays") fall in a chunk separate from the number they belong to.
  - Recycling centre: "Mattresses" is a 7-token orphan chunk from OCR, outside its table.
  - Written Statement: the section path starts with "of Services" (the title was split into two H1 headings).
  - Headerless tables get a generic "Column 1 | Column 2" header.
- **Citations of table chunks (Step 6):** a table chunk that spans pages 2–4 has `page` = 2, but the row the answer uses may be on page 3. The agent must cite the right page, or the chunk must carry a page per row.

- The raster-table refinement (RapidOCR word boxes), when time allows (D-011).
- Upload time is dominated by the visibility OCR. Option: lower its DPI, after measuring.
- The OCR models must be baked into the arm64 Docker image (the DGX may be offline).
- Avast antivirus may interfere with new Python processes: add exclusions if connection resets reappear.
- Ownership of Steps 5, 6, 8 and 10 still has to be agreed with Lorenzo (proposal in `docs/integration-brief.md`).

## Working notes for Claude

- Use `127.0.0.1`, never `localhost`.
- uv downloads need `--system-certs`.
- Build special characters with `chr()` and scan for invisible characters after editing; `\u` escapes get decoded into real characters.
- Talk to the user in Italian; write all artefacts in English.
- Stop for review at the end of each step.
