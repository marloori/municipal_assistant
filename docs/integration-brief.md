# Integration brief: start here

Written on 26 Nov 2026, updated on 28 Nov, for Lorenzo and for the Claude session on his machine. It is a **proposal**: nothing here is decided until both owners agree. The meeting planned for 27 Nov did not happen, so the next chance to agree is Sun 29 Nov.

## 1. What to read, in order

1. This file.
2. `docs/status.md`: where the work stands and what is open.
3. `CLAUDE.md`. Section 2 comes from the Delivery Pack and is not negotiable. Section 8 is the step plan.
4. `docs/decisions.md`: why each choice was made (D-001 to D-021), with measurements.
5. `docs/journal/2026-11-26.md`. Its last section holds the PostgreSQL handover notes: what must stay intact, and how to add chat history.
6. `docs/rag-for-dummies.md`: the whole pipeline in plain words.
7. `docs/release-runbook.md`: release day, step by step.

**Notes for Claude:**
- Read the branch `origin/review/step-9-docker`: it contains every step, the earlier `review/...` branches included. Read without checking out, for example `git show origin/review/step-9-docker:docs/status.md`. Change nothing until the plan is agreed.
- This branch's `CLAUDE.md` and the one on `develop` are different files. Until they are merged, neither is the shared rule set: treat the other one as information.

## 2. Where things stand

**`review/step-9-docker`**: work of the frontend and databases owner, with Steps 0–9 except 6 and 7. Its history is unrelated to `develop`: the branches share no commit.

- Done, Steps 0–4:
  - corpus safety audit and hidden-text quarantine;
  - ingestion with OCR for scanned pages;
  - `POST /documents` and `/health`;
  - hybrid retrieval with a rerunnable evaluation: recall@10 96.9 %, regression gate;
  - PostgreSQL users, roles and an append-only audit log;
  - sign-in and admin API;
  - frontend built against a mock.
- Done on 28 Nov, after this brief was first pushed:
  - **Step 5:** the dummy case service (D-019, `dummy_cases/README.md`);
  - **Step 8:** the acceptance runner, with 8 cases plus the smoke check (D-020, `tests/acceptance/README.md`). Its D-020 section "What Step 6 must do" lists what `/chat` has to satisfy;
  - **Step 9:** the app's arm64 image, the `app` and `dummy_cases` services in compose, the release runbook, and a rehearsal from an empty index (D-021).
- 429 tests; ruff and ty clean.
- Not started:
  - Step 6: chat agent and `POST /chat`;
  - Step 10: slides.
- Step 7, the frontend wiring to the real chat, waits for Step 6.

**`feat/multi-turn-chat`** (Lorenzo):
- a multi-turn chat service with a token budget and summarisation of old turns;
- the OpenAI client on the Responses API through OpenRouter;
- prompts kept in files;
- Phoenix tracing;
- a terminal CLI;
- an `InMemoryConversationStore` behind a `ConversationStore` protocol, meant to move to PostgreSQL.

On 28 Nov he added an evaluation harness: 10 Workshop 2 cases on field extraction and urgency, run as Phoenix experiments. He also added a JSON output contract (`answer`, `fields`, `urgency_level`).

It is pure Python with no LangChain, so it fits both rule sets. It is the first part of Step 6. It has no retrieval, tools, `/chat` endpoint or confirm flow yet.

Two things to fix there:
- its `CLAUDE.md` contains committed merge-conflict markers (lines 72–111);
- its schema has no citations, which `/chat` must return.

## 3. Overlaps to resolve

| # | Topic | `review/step-9-docker` | `feat/multi-turn-chat` | Proposal |
| --- | --- | --- | --- | --- |
| 1 | Project layout | uv workspace (root plus members `app` and `dummy_cases`), one root `uv.lock`, tool config in the root `pyproject.toml`, tests in the root `tests/` (`unit`, `integration`, `eval`, `acceptance`) | `app/` as a standalone project: `app/uv.lock`, `app/ruff.toml`, `app/pytest.ini`, tests in `app/tests/` (the root copies were removed on 28 Nov) | Pick one layout, one lock file and one copy of the tests. A workspace also fits `dashboard/`, as it already fits `dummy_cases/` here. |
| 2 | Settings | `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`, plus separate `EMBEDDING_*`, Qdrant, PostgreSQL and session settings | `OPENAI_BASE_URL`, `OPENAI_API_KEY` (required), `MODEL_NAME`, plus budget, history and tracing settings | One `Settings` class with one naming scheme. Do not require a key, because local vLLM and Ollama do not need one. |
| 3 | Entry point | `uvicorn --factory municipal_assistant.api.app:create_app` | `python -m municipal_assistant` (terminal chat) | Not a real conflict: keep both. The CLI and `POST /chat` call the same `ChatService`. Optional `main.py` with `app = create_app()`. |
| 4 | Test markers | `live` = real model calls; PostgreSQL tests in `tests/integration/` skip when the database is down | `integration` = real paid model calls | One vocabulary, for example `live` for models and `integration` for real services. |
| 5 | `compose.yaml` | Qdrant 1.20.2, PostgreSQL 17, `dummy_cases` and `app` (explicit variables, image tags), bound to 127.0.0.1 | empty | Start from this one. Lorenzo owns compose: review it and add Phoenix. |
| 6 | `.env.example` | data stores, embeddings, sessions, seed passwords | OpenRouter, budget, history, tracing | Merge both lists. |
| 7 | `.gitignore` | tracks 3 files in `context/`, which `CLAUDE.md` cites as sources of truth; ignores `fusion_code/` and generated outputs | ignores the whole of `context/` | Decide whether `context/` is shared. Keep the other ignores. |
| 8 | `CLAUDE.md` | requirements, architecture, security, step plan | project map, commands, conventions, teamwork rules | Merge into one file, with his teamwork rules: `develop`, `feat/` branches, PR review by the other owner, no force-push. |
| 9 | Chat history | handover notes describe `db/conversations.py` and new tables in `init.sql` | in memory, behind a protocol | Lorenzo implements the PostgreSQL store. The conversation key is the contract's `chat_id` cookie (`CLAUDE.md` §2.1). |

Small item: the Phoenix endpoint uses `localhost`. On Windows `127.0.0.1` avoids about 2 s per request (IPv6 is tried first).

## 4. Open questions that change the plan

- **Release chat model.** It must be open weights, served by vLLM on the DGX Spark (`CLAUDE.md` §1, §3). gpt-5-mini on OpenRouter is fine for development. Tool calling and the "cannot verify" behaviour, however, must be tested on the release model. Choose it early, and develop against the same model where possible.
- **Responses API or Chat Completions.** Not verified yet: does the vLLM version on the Spark, and does Ollama, serve `/v1/responses` with tool calls? If not, the client must be able to use Chat Completions.
- **Async and sync.** `ChatService` is async; the repositories and the ingestion are sync. FastAPI accepts both; sync calls made from async code go through `run_in_threadpool`.
- **Pending write proposal** (`confirm` / `cancel`, `CLAUDE.md` §2.3): kept in memory or in PostgreSQL? This is decided in Step 6.
- **Stored conversations:** the retention period, who may read them, redaction of secrets. Citizen letters are never stored.

## 5. Proposed owners (to agree)

| Area | Proposal |
| --- | --- |
| Ingestion, Qdrant, retrieval, frontend | frontend and databases owner (done through Step 4) |
| PostgreSQL from now on, starting with chat history | Lorenzo |
| Chat service: LLM loop, history, `POST /chat` with the `chat_id` cookie, the chat model (Step 6) | Lorenzo (started) |
| Step 6 tools: `search_policies` with citations from chunk ids, the case client, the deterministic confirm flow and its read-back | frontend and databases owner (proposed on 28 Nov; they built the dummy and the acceptance runner that test these paths) |
| Dummy case service (Step 5) | done on 28 Nov by the frontend and databases owner (branch `step-5-dummy-cases`, D-019) |
| Frontend wiring to `/chat` (Step 7) | frontend and databases owner |
| Acceptance runner (Step 8) | done on 28 Nov by the frontend and databases owner (D-020) |
| Compose (Step 9) | Lorenzo; the app image, a compose proposal and the runbook were done on 28 Nov by the frontend and databases owner (D-021) |
| Slides (Step 10) | to agree |
| Streamlit back-office (Step 9b, P1) | Lorenzo |

## 6. Proposed integration sequence

1. **At the meeting:** agree the decisions in sections 3 to 5.
2. **If `feat/multi-turn-chat` is ready,** merge it into `develop` first. Then the integration resolves every overlap once. Otherwise integrate this branch first and rebase the chat branch on it.
3. **Create `feat/integrate-steps-0-9` from `develop`** and run `git merge --allow-unrelated-histories origin/review/step-9-docker`. This keeps both histories, and every conflict is resolved once, in one merge commit. Do the merged `CLAUDE.md` first.
4. **Check:**
   - `uv sync` and `docker compose up -d qdrant postgres`;
   - `uv run pytest`: all tests from both branches pass, and the PostgreSQL integration tests run rather than skip;
   - `uv run ruff check .` and `uv run ty check`;
   - `node --test frontend/tests/`.
5. **Open a PR into `develop`;** the other owner reviews it.
6. **After the merge:** update `docs/status.md` and the owners in `CLAUDE.md`. Each step then gets its own `feat/` branch from `develop`.

## 7. Prompt for the Claude session on Lorenzo's machine

> Run `git fetch`. Read the branch `origin/review/step-9-docker` without checking it out, starting from `docs/integration-brief.md`, then `docs/status.md` and `CLAUDE.md`. Compare it with `develop` and `feat/multi-turn-chat`. For each item in section 3 of the brief, agree or propose an alternative with the reason. Then propose a merged `CLAUDE.md` outline and owners for the remaining steps. Do not change any files.
