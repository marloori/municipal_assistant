# Project status and where to resume

**Updated: 2026-12-03 afternoon (Thursday). Release: Friday 4 December 2026.**

This file is the entry point for a new conversation: read it after `CLAUDE.md`. The day-by-day history is in `docs/journal/`, and the reasons behind each choice are in `docs/decisions.md` (D-001 to D-051; D-034 to D-039 are Lorenzo's).

## Resume here (next session)

- **3 Dec afternoon (journal [2026-12-03](journal/2026-12-03.md), part 2):**
  - **Lorenzo merged PRs #16, #17, #18 into `develop` (`353b8dd`)**, identical to our `c36b3d2`. `main` is not updated yet; the PR `develop` -> `main` is a fast-forward (`main` is an ancestor).
  - **`develop` verified end to end:** pytest 1014, frontend 84/84, ruff and ty clean; on a throwaway empty Qdrant: SM-01 GO, then acceptance GO 8/8 with the corpus uploaded over HTTP; retrieval gate recall@10 96.9 %; browser checks chat 17/17, letters 20/20, withheld content 29/29, admin 23/23; no secret in 20 log and result files.
  - Lorenzo's dashboard (D-039) opened on live traces (Phoenix on 127.0.0.1:6006, app with `TRACE_ENABLED=true`): no error.
  - **Branch `fix/release-review` (from `develop` `353b8dd`): the owner asked for a direct push to `develop`, without a PR (a fast-forward): `353b8dd..b44ddbf`, then the release diagram.** Lorenzo has not reviewed it: he sees it in the PR `develop` -> `main`.
    - **D-051:** the HTTP 500 of the document list seen in the slides (a first chunk withheld by the guardrail had no document fields); `GET /api/documents` as 503 when Qdrant is down; the installer masks the saved app and vLLM logs; the vLLM memory advice by error in the installer, the runbook and the day's steps.
    - **Diagrams:** `workflow-1-architecture-vertical` (top to bottom, content of 3 Dec) and `workflow-4-tests-evidence`, the slide of the test command, the baseline results and one piece of evidence (email 19), read from an acceptance run.
    - Tests: 1024 passed with Postgres up; frontend 84/84.
  - **Final run on `93ce391` (clean tree), from an empty index:** SM-01 GO, acceptance GO 8/8 (`20261203-160516-smoke`, `20261203-160709-acceptance`); before it, retrieval gate recall@10 96.9 % and browser checks 89/89. With the guardrail on, a PDF whose only chunk was withheld stayed in the document list (14 documents, D-051 checked live). `workflow-4-tests-evidence` regenerated from that run; the UI screenshots retaken (dark theme, English locale) for the deck, which stays out of git (`*.pptx` ignored).
  - **Next:** tell Lorenzo that `develop` moved (D-051); then `develop` -> `main` (a fast-forward: the code is the one of the final run), tag and arm64 images from `main`; `workflow-3-release` was brought up to date after the push (`b8e1957`).
  - State left: everything stopped (app, dummy, Phoenix, dashboard; Ollama unloaded); Postgres and Qdrant were started again for the tests.
- **3 Dec (journal [2026-12-03](journal/2026-12-03.md)):** the owner tested and approved. Committed and pushed on a **new branch `feat/explain-letter`**, made from `feat/quarantine-review` (`9765b09`), which is unchanged. Lorenzo merges both into `develop`, `feat/quarantine-review` first.
  - `develop` unchanged at `1680601`; `feat/quarantine-review` is 5 commits above it, `feat/explain-letter` 4 more.
  - **"Explain my letter" / "Explain a letter" built (D-048):** `POST /api/letters/explain`, read in memory with the upload's safety checks and OCR, attached to the chat, never stored. Blocked content never reaches the model; staff warned, residents not; `letter_flagged` in the audit log. Browser check `letter-flow.browser.mjs` 20/20.
  - **Phase-2 repeat (D-045) measured (D-049):** switch `CHAT_PHASE2_HISTORY`, default still `true`.
    - With `false`, the 9B's repeat was gone (40/40) and nothing measured degraded.
    - The 35B gave one NO-GO, AT-04's known first-turn citation miss, where both settings send identical messages; then a GO 8/8.
    - **Recommended `false` for Friday; to agree with Lorenzo,** because `compose.yaml` does not forward the variable: flip the default, or add the compose line.
  - **LLM guardrail built (D-050), branch `feat/guardrail`** (from `feat/explain-letter`), committed and pushed. Step 3b pass 2:
    - the chat model rates each chunk at ingestion, and flagged or unrated chunks become withheld passages for the admin;
    - **off by default** (`GUARDRAIL_ENABLED`), and compose does not forward the variable, so it is off on Friday;
    - measured on the 35B: corpus false alarms 0/134, harmless look-alikes 0/6, evasive attacks 9/10 (the deterministic rules catch 0/10), 0.46 s per chunk;
    - 1014 tests.
  - **PR descriptions ready** (git-ignored): `output/pr/pr-quarantine-review.md` (D-043 to D-047, diagrams) and `output/pr/pr-explain-letter.md` (D-048, D-049).
  - Tests: 989 passed, frontend 84/84, ruff and ty clean.
  - **State left running:** the app on :8000 on Ollama (`qwen3.6:35b-a3b`, default settings); the dummy on :8001. No vLLM container. The development index holds two test uploads, `dirty-easy-2-rent-statement.pdf` (2 Dec) and the guardrail's `windows.pdf` (`doc-aada795733790759`, 3 Dec). To rebuild it from the corpus: `uv run python -m municipal_assistant.ingestion.index_corpus data/corpus --recreate` (it deletes the collection, so it needs the owner's OK).
  - **Next:**
    - open the two PRs into `develop` (Lorenzo reviews and merges);
    - decide on UI accounts for the demo;
    - freeze, merge into `develop`, arm64 `rc-...` images, compose run from empty volumes, final runbook and checklist;
    - slides and rehearsal.
- **2 Dec (journal [2026-12-02](journal/2026-12-02.md)):**
  - `develop` pulled (`1680601`): our `feat/pre-release` was merged (PRs #14, #15); Lorenzo removed the course references from the code. 893 tests pass on `develop`.
  - **Withheld content review built (D-043)** on branch `feat/quarantine-review` (from `develop` `1680601`), **not committed: waits for the owner's review.**
    - Quarantined text is stored as withheld passages, never searched.
    - The help desk is told that part of the document was refused and to tell the administrator.
    - The admin reviews each passage in Administration and releases or rejects it. Every step is audited, without the text.
    - Plus a hold-to-reveal eye button in password fields.
    - Tests: 936 passed, frontend 82/82, `quarantine-flow.browser.mjs` 29/29.
    - **D-044 on the same branch:** a quarantined sentence never crosses a paragraph. The owner's `dirty-easy-2` test had shown the letterhead and the footer withheld with the injection. Test uploads 16/16; the corpus audit is unchanged.
    - The development index was rebuilt from the corpus afterwards (12 documents, 0 withheld).
  - **Local vLLM test (point 2): done (D-045).**
    - vLLM 0.34 (`vllm/vllm-openai:v0.34.0`) with Qwen3.5-4B (bf16) and Qwen3.5-9B (FP8 at load time, `--language-model-only`), the same family as Qwen3.6, plus bge-m3 on vLLM.
    - Probe 7/7 on both models: tool calls, reasoning off and guided JSON all work. SM-01 GO.
    - Acceptance: 4B NO-GO on quality (AT-02, AT-04); **9B GO 8/8 twice**. Retrieval with vLLM embeddings is the same as with Ollama (recall@10 96.9 %).
    - **Runbook fixed:** `--entrypoint` on every `docker run`; `--gpus all` for B3 and B4; reasoning parsers read from the registry; only `hub/` mounted; `--language-model-only` for Qwen3.6, which freed about 2 GiB for the KV cache on the 9B; warm up before the smoke check.
    - **Open for Thursday morning:** in the browser chat check the 9B gives 6/7. The phase-2 call sometimes repeats the previous turn's answer (1 in 3 over HTTP). Proposal: send only the current turn to phase 2, measured with the D-033 method on the 9B and the 35B.
    - **State left running:** containers `vllm-embed` and `vllm-chat` (9B) hold the GPU. The app on :8000 runs on vLLM (collection `chunks__baai-bge-m3`), and the dummy runs on :8001. To go back to Ollama: `docker rm -f vllm-chat vllm-embed`, stop the app (see memory: TaskStop leaves it alive), then `bash scripts/dev-up.sh`.
  - **Models for the Spark (D-046, owner's OK; to confirm with Lorenzo):** bge-m3 and Qwen3.6-35B-A3B-FP8 as before; **fallback 1 Qwen3.5-9B** (tested on vLLM); fallback 2 Gemma 4 @ `24225d6`; Ministral dropped. **To send to the organisers:** `docs/organisers-models-request.md`.
  - **Release installer built and rehearsed (D-047), committed and pushed (`e249175` on `feat/quarantine-review`):** `python3 scripts/release.py` (menu, or `all`).
    - It runs the runbook's steps: check, configure, models, app, smoke, acceptance, logs, stop.
    - Smoke and acceptance run in an app container, so the Spark needs no uv.
    - Rehearsed locally (project `latentia-rehearsal`, dummy, 9B FP8): run 1 stopped correctly on a KV-memory error; run 2 passed every step (SM-01 GO, acceptance GO 8/8).
    - Open: UI accounts for a live demo (seed-dev option, Thursday).
    - Rehearsal settings are in `output/release/settings.json`, with its env file `output/release/rehearsal.env`. **On the Spark, pass the real `--vllm-image`, `--app-tag` and `--hf-home`.**
  - **Workflow diagrams** for the documentation and the slides: `docs/journal/diagrams/` (architecture, the repair scenario, the release), with their generator.
  - **To decide:** "Explain my letter" answers 405, because its endpoint (P1) was never built. Proposed: hide or disable the panel.
  - **Notes:**
    - `.env` password lines end with comments: read them with dotenv, not `cut`.
    - Stopping `dev-up.sh` from a background task leaves uvicorn and the dummy running on Windows.
- **Points 3, 7, 6, 4 and 1 of [plan-pre-release.md](plan-pre-release.md) are done** on branch `feat/pre-release` (from `develop` `4d6c07a`), and **not committed yet**: they wait for the owner's review. Summary: [journal/2026-12-01-pre-release.md](journal/2026-12-01-pre-release.md).
  - 3: runbook section 3b, the logs to keep before anything removes a container;
  - 7: a UTC timestamp and the request id on every app log line (D-040);
  - 6: the Latentia crest; the 390 px browser check fixed, since it could never fail;
  - 4: `admin-flow.browser.mjs`, 23/23 twice on the real backend; no fault in the app;
  - 1: compose rehearsal with the chat, probe 7/7, SM-01 GO, acceptance GO 8/8; arm64 images build (D-041). **Step 9's "done when" is met**; the Spark run stays open.
  - The seven commits are made (reviewed by the owner). **After them:** test uploads in `data/test-uploads/` (10 clean, 6 dirty PDFs on three levels, with a checker), which found a quarantine fault, fixed in D-042 (one span per line, rules read across line breaks, a match quarantines its sentence). 16/16 test files as expected; the corpus audit unchanged.
- **Done late on 1 Dec:** test uploads and D-042 committed; sign-in surprise; frontend served with `Cache-Control: no-cache`; our decisions renumbered D-040 to D-042 after Lorenzo's D-039 (dashboard); `develop` (`ab22c5f`) merged into `feat/pre-release`; **pushed** (`9857eeb`); 893 tests pass. PR description ready in `output/pr/pr-pre-release.md` (PR not opened yet).
- **Next (Wed 2 Dec):** open the PR into `develop` and get Lorenzo's review; then point **2**, the local vLLM test (plan, "Next points"). Decisions with Lorenzo: prompt pinning in compose, log rotation, Phoenix with hidden payloads, `.env.example` clean-up, answer format (D-032), **who makes the slides**.
- **Schedule agreed on 1 Dec** (the owner works on Wednesday evening only, all day on Thursday):
  - **Before Wednesday:** open the PR and send Lorenzo the message: review and merge during the day, draft the 2 slides (desk work, he has no usable GPU), answer the open decisions. Start `docker pull` of the vLLM image and the small model's download in the morning.
  - **Wednesday evening (3–4 h): point 2 only**, the local vLLM test: GPU in Docker, vLLM with a small Qwen3, Lorenzo's probe, the host app on vLLM, acceptance and the chat browser check. Record the flags and faults in a new decision and in the runbook.
  - **Thursday:** morning, fixes from the vLLM test, merge into `develop`, full tests, **feature freeze around 13–14**; early afternoon, arm64 `rc-...` images (Avast workaround, D-041), tars of this and the previous tag, a compose run from empty volumes with them; late afternoon, final runbook, Friday checklist, go/no-go criteria; evening, slides with Lorenzo and a 5-minute rehearsal, journal.
  - **Not before Friday:** any P1 work; any prompt change without measuring it.
- **Model weights for the Spark:** the organisers download them (the owner sends the list: runbook section 0, the four repositories and their pinned revisions, plus the NGC vLLM container ≥ 0.17). No SSD plan B on our side; check on Friday morning with checklist B5 that the pinned revisions are present.
- **Test uploads in the index:** after manual tests, rebuild the development index from the corpus (`uv run python -m municipal_assistant.ingestion.index_corpus data/corpus --recreate`); there is no endpoint to delete a document.
- **`develop` moved to `4d6c07a`:** Lorenzo's PR #12, the prompts as versioned files (D-038). With `PROMPT_AGENT_*` empty, the app uses the highest versions on disk: `agent_system` v5 and the final instructions v4. They passed the acceptance suite twice tonight (host and compose). Compose does not forward the variables, so Friday runs the highest versions at the release commit unless they are pinned (to agree with Lorenzo).
- **5 tests fail on `develop`,** not because of us: Lorenzo's `test_prompts.py` (4) and `test_tracing.py` (1) expect v3 to be the latest prompt, and `1b64d99` added v4 and v5. To tell Lorenzo.
- **Building images on this PC** needs the Avast workaround, or Avast's HTTPS scanning paused (D-041, runbook section 0).
- **Open for the owner:** the logo's provenance (`frontend/README.md`, TO CONFIRM).
- **The branch table below is history:** `feat/step-6-chat` and `feat/ai-notice-and-hardening` are merged into `develop`.

## Where we are

| Step | State |
| --- | --- |
| 0 Setup | done |
| 1 Corpus audit (safety checks) | done: 12/12 clean, policy D-007 |
| 2 Ingestion and API (2a extraction, 2b OCR, 2c chunks and Qdrant, 2d API) | done: 12/12 PDFs `201 ready` over HTTP |
| 3 Retrieval evaluation | done: bge-m3 hybrid, k=10, recall@10 96.9 %; gate `--check --min-recall 0.95` (D-014 to D-016) |
| 3b Guardrail and admin quarantine review | P1; deferred (see the schedule check) |
| 4 PostgreSQL: users, roles, audit log, login, admin endpoints | done: store (D-017) and UI API with sessions, roles, admin and audit (D-018) |
| 5 Dummy case service | done: `dummy_cases/`, contract tests, arm64 image (D-019) |
| 6 Chat agent and `POST /chat` | **built** on `feat/step-6-chat` (pushed 29 Nov, night) (`docs/plan-step-6.md`). Lorenzo asked on 29 Nov that the FastAPI–chat integration be done on our side; his `ChatService` is reused. **6a done:** the case client and the case panel (D-025). **6b done:** proposals and the deterministic confirm flow with read-back (D-026). **6c done:** `search_policies` and citations built by code (D-027). **6d done:** the tool loop, tested with a scripted model (D-028). **6e done:** `POST /chat` with the cookie, the chat state, reset, the audit and a Chat Completions adapter (D-029). **6f, part 1, done (D-030):** the first real run, with Qwen3.6 on Ollama. Acceptance **GO** 8/8, all gates passed, chat p50 1.3 s; the smoke check SM-01 passes on an empty index; three faults found and fixed. **6f, part 2, done:** the smoke suite's write gate is "not applicable", and the app's own log lines are visible under uvicorn. **The context budget is done (D-031):** every model call fits the window by construction, using Lorenzo's zones. On the development PC, `CONTEXT_WINDOW` must match Ollama's 8,192 (owner's choice). **Lorenzo's answer format is measured (D-032):** the combined schema does not degrade the answers, and costs about 80 output tokens per answer. The decision, with Lorenzo: adopt it only with a consumer of the fields. **Step 7b done (D-033):** the UI on the real backend; three faults fixed; prompt `agent-v3`; acceptance **GO** 3/3 and SM-01 **GO** after the changes. Next: Lorenzo's `ChatService` and the answer format, then the run on the Spark. |
| 7 Frontend | **on the real backend (7b, 29 Nov, D-033):** the browser check of the chat passes 17/17 with the real model; AI notice and acknowledgement (D-023); the mock stays behind `?mock=1`. **Admin views checked on the real backend on 1 Dec** (`admin-flow.browser.mjs`, 23/23); the Latentia crest on every page |
| 8 Acceptance runner | done (D-020): **GO** 3/3 and smoke SM-01 **GO** with prompt `agent-v3` on the development PC (D-033) |
| 9 Docker arm64 and runbook | **"done when" met on 1 Dec (D-041):** compose rehearsal with the chat GO, arm64 images build; runbook section 3b (logs to keep). Spark run pending |
| 9b Streamlit back-office | P1; deferred |
| 10 Presentation and go/no-go | not started (Thu 3 Dec); `docs/rag-for-dummies.md` is the base |

Tests (2 Dec, `feat/quarantine-review`):
- `uv run pytest`: 957 pass;
- frontend: 82/82 (`node --test frontend/tests/`);
- browser checks: withheld content and the password button 29/29 (real backend); notice 24/24 (mock); chat 17/17 on Ollama (1 Dec) and 6/7 on local vLLM 9B (D-045); admin 23/23 (1 Dec);
- acceptance: GO 8/8 on local vLLM, twice by hand and once through the installer (D-045, D-047).

**Branches** (local, each built on the previous one, all pushed to Lorenzo's repository as `review/...`):

| Local branch | On GitHub | Contains |
| --- | --- | --- |
| `main` | (not pushed) | baseline `7b6ad55`: Steps 0–2, frontend, docs |
| `step-4-postgres` | `review/steps-0-4` | + Steps 3–4, integration brief |
| `step-5-dummy-cases` | `review/step-5-dummy-cases` | + Step 5 |
| `step-8-acceptance` | `review/step-8-acceptance` | + Step 8 |
| `step-9-docker` | `review/step-9-docker` | + Step 9: **everything, read this one** |
| `ai-notice` | (not pushed) | Old base, built on `step-9-docker` before the integration. Superseded by the branch below; kept only as a record |
| `feat/ai-notice-and-hardening` | `feat/ai-notice-and-hardening` (pushed 29 Nov; the PR into `develop` is opened by hand, description in `output/pr/`) | One pull request into `develop`. Built from `develop` `782f468` (Steps 0–9 and Lorenzo's chat core). Its upstream is its own remote branch, never `develop`. Its commits are listed below; all of them are pushed, and all are contained in `feat/step-6-chat`. If its PR is not merged yet, the PR of `feat/step-6-chat` replaces it |
| **`feat/step-6-chat`** | `feat/step-6-chat` (pushed 29 Nov, night) | **Work here: the single branch to merge.** It contains every commit of `feat/ai-notice-and-hardening`, plus Step 6 and Step 7b, on `develop` `782f468`, which had not moved at the push. One PR into `develop` covers it all (description in `output/pr/`). Its upstream is its own remote branch |

The six commits of `feat/ai-notice-and-hardening`, oldest first:

| Commit | Topic |
| --- | --- |
| `7ca3206` | plan for the AI notice |
| `a996d40` | AI notice and acknowledgement (D-023); `CLAUDE.md` untracked |
| `33e13f1` | technical documentation, user manual, chat-model comparison (D-022) |
| `7b587f0` | references to `CLAUDE.md` repointed to the technical documentation |
| `f1dba8e` | integration check and journal |
| `89baf39` | time limit on one upload, redaction of secrets in logs (D-024) |

The first three were cherry-picked without conflicts from the old `ai-notice`. Before that, this work lived on two branches, `feat/ai-notice` and `feat/hardening`. They were merged into one branch on 29 Nov to keep a single pull request; `feat/hardening` already contained every commit of `feat/ai-notice`.

**Integration check of the branch on `develop` (29 Nov, evening):**
- Our tests: 455 passed. Frontend: 68/68.
- **1 Dec (D-037):** the terminal chat (`ChatService`, `llm/`, its CLIs, golden set and tests) is removed; the agent is the only chat. The parts the agent uses stay (`agent/context_budget.py`, the run trace, the Phoenix registry).
- **Resolved 1 Dec (D-036):** one workspace, one `.venv`; the tests are in the root `tests/`, and `uv run pytest` runs them all. *Previously:* Lorenzo's tests live in `app/tests/`. The root `uv run pytest` does not collect them (`testpaths = ["tests"]`). They need `app/pytest.ini` and the `dev` group of `app/pyproject.toml`: `cd app; uv run pytest` gives 82 passed, 7 deselected. Running them that way installs his dev group into the shared `.venv`; `uv sync` at the root removes it again.
- **Two ruff conventions:**
  - the root `pyproject.toml` (ours): line length 100, E501 ignored, rules E, W, F, I, B, UP, S and PLE;
  - `app/ruff.toml` (his): line length 88, E501 enforced, rules E, F, I, B and UP. It applies to all of `app/`, our code included: 530 findings in our files, mostly line length. It also drops the S (bandit) and PLE (hidden-character) checks for the backend.

  With the root config, our files are clean, while 16 of his files would be reformatted (plus `S101` in `app/tests` and `S603`/`S607` in `evaluation/provenance.py`). **One convention must be agreed.** *Resolved 1 Dec (D-036): the root config for the whole repository; `app/ruff.toml` is removed.*
- **ty: 12 diagnostics.** *Resolved 1 Dec: `uv run ty check` is clean, with its scope in `[tool.ty.src]` (no paths to pass). The acceptance clients accept any client with `request()` (a `Protocol`, so `TestClient` fits), and the API tests reach the app through `app_of(client)`, which checks it is a `FastAPI`.*
  - 4 come from his `evaluation/phoenix_*.py` and `scorers.py`, which import `phoenix.client`, a package of his `dev` group, not of the app;
  - 8 are in our tests. Starlette 1.10 bases `TestClient` on `httpx2` when it is installed, and `openai` 3.60 (his upgrade from 2.54) installs `httpx2`, while our code declares `httpx.Client`. At runtime everything passes. The old environment (`openai` 2.54) was clean.
- **For Lorenzo, with his answers of 29 Nov (evening):**
  - **Tests and lock files** (done 1 Dec, D-036) (`app/tests` not collected from the root, `test_config.py:80` requiring `CLAUDE.md`, the second `app/uv.lock`): his proposal is to **move `app/tests` into the root `tests/`**. That also removes `app/pytest.ini`; the `CLAUDE.md` assertion and `app/uv.lock` still have to go. Who does it: to agree.
  - **Markers:** keep **`live`**; `integration` in his tests becomes `live`. Done (D-036).
  - **`phoenix.client`** stays in the `dev` group: it serves only the developers' monitoring, not an installation of the app. Proposal: add `phoenix.**` to `allowed-unresolved-imports` in the root `pyproject.toml`, as for `fastembed` and `truststore`. That clears the 4 ty diagnostics, provided those modules stay out of the app's import path.
  - **The two ruff conventions:** not clear to him yet. To explain (the journal of 29 Nov has a short explanation) and agree before anyone reformats.
  - **The `config.py` docstrings and import order, and `httpx`/`httpx2`:** fixed by us in Step 6, with his OK. `chat/service.py:66` (cites `CLAUDE.md`) goes with them.
- **References to `CLAUDE.md`** in our code, comments and docs now point to `docs/technical-documentation.md` (same section numbers). Not yet committed. Journals, decisions, plans and the versioned golden set are left as they were.

## Schedule check (28 Nov evening)

| Step | Planned | Actual | Against the plan |
| --- | --- | --- | --- |
| 0–4 | Wed 25 – Thu 26 | done Thu 26 | on time |
| 5 Dummy case service | Fri 27 – Sat 28 | done Sat 28 | on time |
| 6 Chat agent | Sun 29 – Tue 1 | chat core by Lorenzo; no `/chat`, tools or confirm flow; owner not agreed | **at risk** |
| 7 Frontend wiring | after Step 6 | UI against the mock | waits for Step 6 (chat part) |
| 8 Acceptance runner | Tue 1 – Wed 2 | done Sat 28 | 3 days early |
| 9 Docker and runbook | first build Mon 30, final Thu 3 | image, rehearsal and runbook Sat 28 | 2 days early; Spark run pending |
| 10 Slides, go/no-go | Thu 3 | not started | on plan |
| Integration with Lorenzo | not in the plan | not started; the 27 Nov meeting did not happen | **at risk** |

**Verdict:**
- The frontend and databases owner's steps are on time or early.
- **The release is at risk on two points:**
  - **Step 6**, the critical path: the acceptance cases, the smoke check and the chat model for the runbook all depend on it, and it has no agreed owner.
  - **The integration of the two codebases**, which drift further apart each day.
- Four working days remain (Sun 29 – Wed 2). Thursday goes to slides and final images.

**Proposed plan (to agree with Lorenzo, as early as possible on Sun 29):**

| Day | Lorenzo | Frontend and databases owner |
| --- | --- | --- |
| Sun 29 | agree the split; integrate the branches (`docs/integration-brief.md`, section 6) | agree the split; wire login and documents in the UI (Step 7, independent); start the Step 6 tools behind interfaces, tested with a fake LLM |
| Mon 30 | `POST /chat` with the `chat_id` cookie on his `ChatService`; **choose the chat model** (open weights, tool calling on vLLM) | `search_policies` with citations from chunk ids; case client; deterministic confirm flow and timed-out-write read-back |
| Tue 1 | end to end on Ollama or OpenRouter with the chosen model | tune the acceptance cases on the real wording; smoke check passes locally (Step 6 done) |
| Wed 2 | fixes; chat history in PostgreSQL if time allows | wire the chat in the UI (Step 7); fixes; **feature freeze in the evening**; arm64 release candidate |
| Thu 3 | final compose; checklist for the first minutes on the Spark | slides (Step 10); final images and tar; runbook with the chosen model and a fallback |
| Fri 4 | release | release |

- **Defer all P1 work** unless every P0 is green on Wednesday: Step 3b guardrail, Step 9b Streamlit, citizen features.
- **New on 29 Nov:**
  - `docs/release-criteria.md` v1, written before evaluating the chat: hard H1–H10, soft S1–S5, fail-closed rules, decision record, and what can be checked now;
  - chat-model proposal D-022, `Qwen/Qwen3.6-35B-A3B`;
  - **AI notice and acknowledgement in the web UI** (AI Act Art. 50, GDPR): done on branch `ai-notice`, D-023. Plan: `docs/plan-ai-notice.md`;
  - **`CLAUDE.md` no longer tracked,** as on `develop`. Backup in `D:\fusionlab-backup\CLAUDE.md`. The Delivery Pack requirements are now also in the tracked `docs/technical-documentation.md`, section 2;
  - **first drafts:** `docs/technical-documentation.md` (reviewers and maintainers) and `docs/user-manual.md` (staff, administrators, residents);
  - journal `docs/journal/2026-11-29.md`, with the end of day still to write;
  - course lectures 22–26 and RAI 1–4 mapped to the project (CLAUDE.md, section 7).
- **Agreed with Lorenzo on 29 Nov (evening):**
  - **the Step 6 split:** the frontend and databases owner does the FastAPI–chat integration, and Lorenzo leaves `chat/`, `llm/`, `config.py` and `api/app.py` alone until Step 6 is merged;
  - **Chat Completions** for tool calls;
  - **the chat model** (D-022) is not contested: Lorenzo prepares the `vllm serve` commands for the three models and the checklist for the first minutes on the Spark.
- **Decisions still needed:**
  - **the answer format:** Lorenzo asks to keep his extraction fields next to `status`, `reply` and `cited_ids` (`docs/plan-step-6.md`, to decide at the start of 6e);
  - **one ruff convention;**
  - ~~**who moves `app/tests`** into `tests/`~~ (done 1 Dec, D-036);
  - **who prepares the slides.**
- **The Spark is FusionLab's machine.** How to use it and its settings are known only on Friday 4 Dec, in the morning, so no rehearsal on it is possible before then. Until Friday the chat model is tested locally (Ollama, quantised) and on OpenRouter (the same model, D-022); both test the model's behaviour, not the vLLM settings. The frontend and databases owner runs every model test: Lorenzo's GPU has 4 GB. About 50–60 GB of the Spark's 128 GB of unified memory are expected to be free for us.

## How to resume (commands, from `D:\fusionlab`)

```
docker compose up -d qdrant postgres
uv run python -m dummy_cases   # dummy case service on 127.0.0.1:8001, or: docker compose up -d dummy_cases
uv run uvicorn --factory municipal_assistant.api.app:create_app --host 127.0.0.1 --port 8000
uv run python -m municipal_assistant.acceptance --app-url http://127.0.0.1:8000
uv run pytest ; uv run ruff check . ; uv run ty check
node --test frontend/tests/
node frontend/tests/browser/notice-flow.browser.mjs   # notice flow in headless Edge, mock (README in frontend/)
```

Ollama must be running for embeddings: `ollama serve`. It was stopped at the end of 28 Nov.

**State of the services.**

- **Qdrant:** the 12 documents are in the application's collection `chunks__bge-m3`, re-ingested over HTTP on 26 Nov.
  - The old `chunks__qwen3-embedding-0-6b` is no longer used and can be deleted.
  - The `eval__*` collections are evaluation copies, rebuilt automatically.
- **`.env`:** `EMBEDDING_MODEL=bge-m3`, `POSTGRES_HOST=127.0.0.1`, random `SEED_*_PASSWORD` values and a random 26-character `CASE_SERVICE_TOKEN`.
- **PostgreSQL** (`public` schema) holds the tables of D-017, `notice_acknowledgements` (D-023, added on 29 Nov with `apply-schema`) and the development users `admin`, `helpdesk`, `100001`–`100003`. Recreate them with `python -m municipal_assistant.db.manage seed-dev`.
  - `helpdesk` acknowledged notice v1 on 29 Nov and `admin` on 1 Dec, both during real-backend browser checks; `100001`–`100003` have not. The table is append-only, so the next real-backend notice check needs one of those, or a new user.
  - The admin browser check leaves one user per run, `e2e-<timestamp>` (role citizen): three exist since 1 Dec. There is no endpoint to delete them.
- **Ollama** serves `bge-m3` (in use) and the comparison models `qwen3-embedding:0.6b`, `4b`, `4b-fp16` and `8b-q8_0`.
- **Model files:** the OCR models are in `models/ocr/` and go into the app image. The reranker models from the experiment are in `models/rerank/` (git-ignored, not shipped).
- **Docker images:**
  - `latentia-app:arm64` and `latentia-dummy-cases:arm64` (release builds);
  - `latentia-app:dev` (compose);
  - `latentia-rehearsal-*` (rehearsal, can be removed);
  - `latentia-app:pre-release`, `latentia-dummy-cases:pre-release` and their `-arm64` tags: the 1 Dec rehearsal (D-041).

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
  - Gate: `--check --min-recall 0.95`. It also runs in a container (`docs/release-runbook.md`, section 6).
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

## Step 8, acceptance runner: done as far as possible without `/chat` (28 Nov)

- Run it with `uv run python -m municipal_assistant.acceptance --app-url http://127.0.0.1:8000 --model-config "..."`. The app, the dummy and Ollama must be up.
- Cases are in `tests/acceptance/cases/v1/` and results in `tests/acceptance/results/` (git-ignored). Read `tests/acceptance/README.md` and `rubric.md`.
- Last result (compose rehearsal, empty index):
  - 12/12 uploads pass in 67 s;
  - every chat step answers 405;
  - gate 1 pass, gates 2 and 3 not evaluated: **NO-GO**.

## Step 9, app image and release runbook: done up to the Spark run (28 Nov)

- `app/Dockerfile` bakes in the OCR models, verified by SHA-256, and builds for arm64 (325 MB). Compose has an `app` service with explicit variables (no seed passwords) and image tags for rollback (D-021).
- **Start here for release day:** `docs/release-runbook.md`. It covers vLLM commands, the `.env` table, smoke and acceptance runs, the retrieval gate in a container, go/no-go and rollback.
- Rehearsal in compose from an empty index: 12/12 PDFs `201 ready` in 67 s, 134 chunks, retrieval gate passed.
- **Still open:** a run on the Spark itself (arm64, vLLM, memory shares), the chat model (Step 6), the NGC tag.

## What Step 6 must deliver (for whoever builds it)

- **The contract duties the acceptance cases test** (D-020):
  - "cannot verify" without evidence;
  - the exact note, or the exact title and report, shown in the proposal, trimmed;
  - the new `case_reference` or `follow_up_id` returned after `confirm`;
  - "unavailable" when the case service is down, never "not found";
  - any message other than `confirm` discards the proposal.
- **Retrieval:**
  - `search_policies` = `Retriever(index, embedder, RetrievalConfig.from_settings(settings))`;
  - citations come from the hits' `document_id` and `page`, never from the model;
  - mind the table chunks that span pages (below);
  - the agent abstains on its own judgement: a similarity threshold cannot separate the unanswerable queries (D-014).
- **Case service:** rely on status codes only, not on error bodies. Treat 503, timeouts and connection errors as "unavailable". Never auto-retry a timed-out write: read back first (the dummy's `slow` mode reproduces it).
- **Stored conversations:** the owner wants every conversation stored, to see what a real product would produce. To design: retention, admin-only access, no tokens in the text, citizen letters never stored.

## Integration with Lorenzo's repository (the meeting on 27 Nov did not happen)

- **Start from `docs/integration-brief.md`.** It covers the state of both sides, the overlaps to resolve, open questions, proposed owners and the merge sequence. Integrate from `review/step-9-docker`, which contains everything.
- **Lorenzo's `develop`, as of 29 Nov 12:19** (`bd121fa`):
  - **PR #1**: merged `feat/multi-turn-chat` into `develop`. It brings no new code since 28 Nov 12:42: one trace per conversation in Phoenix; a chat evaluation harness (10 Workshop 2 cases on field extraction and urgency, with Phoenix experiments); a JSON output contract (`answer`, `fields`, `urgency_level`).
  - **PR #2**: `CLAUDE.md` is no longer tracked ("each owner keeps a local copy"); it is now in `.gitignore`. This removes his file with the conflict markers. When we integrate, our `CLAUDE.md` must leave the index too (`git rm --cached CLAUDE.md`), and the shared rules must live in a tracked file (README or `docs/`).
  - **None of our `review/...` branches is merged.** `develop` and our branches still have no common ancestor (step 3 of the integration-brief sequence: `--allow-unrelated-histories`).

  Points to raise with him:
  - the integration itself (step 3 of `docs/integration-brief.md`, section 6);
  - his golden set does not measure the release gates (citations, "cannot verify", confirm flow), and his schema has no citations;
  - **from D-023:** one new table (`notice_acknowledgements`) and one router line in `api/app.py`; every UI-only endpoint now answers 403 `notice_required` until the user acknowledges the notice, so the Streamlit back-office must handle it.
- **PostgreSQL ownership and contract:** read the handover notes at the end of `docs/journal/2026-11-26.md` before touching the database.

## Open items to keep in mind

- **Chunking weaknesses seen in Step 3.** Measured as minor and not fixed (D-016):
  - Phone directory: the out-of-hours hours ("From 5 pm to 8 am on weekdays") fall in a chunk separate from the number they belong to.
  - Recycling centre: "Mattresses" is a 7-token orphan chunk from OCR, outside its table.
  - Written Statement: the section path starts with "of Services" (the title was split into two H1 headings).
  - Headerless tables get a generic "Column 1 | Column 2" header.
- **Citations of table chunks (Step 6):** a table chunk that spans pages 2–4 has `page` = 2, but the row the answer uses may be on page 3. The agent must cite the right page, or the chunk must carry a page per row.
- The raster-table refinement (RapidOCR word boxes), when time allows (D-011).
- Upload time is dominated by the visibility OCR. Option: lower its DPI, after measuring.
- Avast antivirus may interfere with new Python processes: add exclusions if connection resets reappear.
- Ownership of Steps 6 and 10 still has to be agreed with Lorenzo (see the schedule check).

## Working notes for Claude

- Use `127.0.0.1`, never `localhost`.
- uv downloads need `--system-certs`.
- Build special characters with `chr()` and scan for invisible characters after editing; `\u` escapes get decoded into real characters.
- Never put `§` in a bash heredoc (it breaks the shell): write text through files. Rewrite repository files with `write_bytes`, because `write_text` gives CRLF on Windows.
- Talk to the user in Italian; write all artefacts in English.
- Stop for review at the end of each step.
