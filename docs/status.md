# Project status and where to resume

**Updated: 2026-11-26 19:30 (Thursday). Release: Friday 4 December 2026.**

This file is the entry point for a new conversation: read it after `CLAUDE.md`. The day-by-day history is in `docs/journal/`, and the reasons behind each choice are in `docs/decisions.md` (D-001 to D-018).

## Where we are

| Step | State |
| --- | --- |
| 0 Setup | done |
| 1 Corpus audit (safety checks) | done: 12/12 clean, policy D-007 |
| 2 Ingestion and API (2a extraction, 2b OCR, 2c chunks and Qdrant, 2d API) | done: 12/12 PDFs `201 ready` over HTTP |
| 3 Retrieval evaluation | done: bge-m3 hybrid, k=10, recall@10 96.9 %; gate `--check --min-recall 0.95` (D-014 to D-016) |
| 3b Guardrail and admin quarantine review | P1, after Step 3 |
| 4 PostgreSQL: users, roles, audit log, login, admin endpoints | done: store (D-017) and UI API with sessions, roles, admin and audit (D-018) |
| 5 Dummy case service | not started; proposed for Lorenzo |
| 6 Chat agent and `POST /chat` | not started; unassigned |
| 7 Frontend | UI done against a mock; to be wired to the real API after Steps 4 and 6 |
| 8 Acceptance runner | not started; unassigned |
| 9 Docker arm64 and runbook | not started (first build was due by 30 Nov) |
| 9b Streamlit back-office | P1; proposed for Lorenzo |

Tests: 290 passing (`uv run pytest`). Local baseline commit `7b6ad55` on `main` (26 Nov), covering Steps 0–2, the frontend and the docs. There is no GitHub remote yet.

## How to resume (commands, from `D:\fusionlab`)

```
docker compose up -d qdrant postgres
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

## Waiting for Lorenzo (the owner is asking him)

- **PostgreSQL ownership and contract:** read the handover notes at the end of `docs/journal/2026-11-26.md` before touching the database. They say who does what (a proposal until CLAUDE.md is updated), what must stay intact for sign-in, roles and the audit log, and how to add chat history.
- How to merge our history into his repo `github.com/marloori/municipal_assistant`: the proposal is a branch from his `develop`, our four local commits (baseline, Step 3, Step 4a, Step 4b, on branch `step-4-postgres`) cherry-picked onto it, then a PR. His `main`, `develop` and `feat/multi-turn-chat` are still at the same skeleton commit.
- The conflicting choices:
  - the uv layout: our root workspace against his `uv sync --project app`;
  - the app entry point: our `api/app.py:create_app` against his `main.py`;
  - one merged CLAUDE.md, with his teamwork rules;
  - sync or async database access;
  - chat sessions in PostgreSQL (his draft) against in memory (ours).
- Whether to keep `context/` out of the shared repo (his `.gitignore` excludes it).
- **The owner wants every conversation stored**, to see what a real product would produce. Design it in Step 6: retention, admin-only access, no tokens in the text, citizen letters still never stored.

## Next steps (to agree with the owner)

- **Step 4** (FD): PostgreSQL users, roles and audit log, login. Planned in parallel and not started.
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
- Ownership of Steps 5, 6, 8 and 10 still has to be agreed with Lorenzo. The GitHub repository and the first commit are still to do.

## Working notes for Claude

- Use `127.0.0.1`, never `localhost`.
- uv downloads need `--system-certs`.
- Build special characters with `chr()` and scan for invisible characters after editing; `\u` escapes get decoded into real characters.
- Talk to the user in Italian; write all artefacts in English.
- Stop for review at the end of each step.
