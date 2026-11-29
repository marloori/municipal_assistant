# CLAUDE.md — Latentia Municipal Assistant

Guidance for Claude Code (and for humans) working in this repository.

- Talk to the user in **Italian**.
- Write **everything produced** in **English**: code, comments, docstrings, docs, UI text, commit messages.
- **Current status and where to resume:** `docs/status.md` (updated at every checkpoint).

---

## 1. What we are building

A front-desk assistant for the Civic Services of **Latentia** (a fictional municipality; its policy documents are adapted from Fife Council).
Sources of truth: email 19 in `context/EMAIL WORKSHOP.md` (Drive: `WORKSHOP/EMAIL WORKSHOP.md`) and `context/LATENTIA-DELIVERY-PACK.pdf`.

**Core scenario (housing repairs).** A resident asks whether their repair is finished. The staff member uses the assistant to:

1. check what actually happened (an inspection is not a completed repair);
2. state what is still unknown;
3. point to the applicable policy, with citations;
4. only after explicit confirmation, leave a note for the repairs team or open a new case.

If the assistant cannot check the record or find the guidance, it says so. It never gives an assurance it cannot back.

**Release day: Friday 4 December 2026.**

- Hardware: a shared NVIDIA DGX Spark (`linux/arm64`).
- Models: we start them ourselves with **vLLM** on that machine, generation and embeddings included.
- Sequence: a 5-minute presentation (2 slides) comes first, then deploy, then rerun the tests against the hosted services.
- Outcome: a no-go must be explained as clearly as a go.

**Team.**

| Area | Owner |
| --- | --- |
| Frontend, Qdrant (vector DB), PostgreSQL | Frontend & databases owner (this workspace's user) |
| GitHub repo, Docker/compose, initial model connections | Lorenzo |
| Dummy case service (Step 5, built 28 Nov) | Frontend & databases owner |
| Acceptance runner (Step 8, built 28 Nov) | Frontend & databases owner |
| Chat agent, slides | **Unassigned — to agree** |
| Streamlit back-office and dashboard (P1) | Proposed: Lorenzo |

---

## 2. Hard requirements (Delivery Pack — do not deviate)

### 2.1 Endpoints our app must expose

The tests call these endpoints **without logging in**, so they stay unauthenticated.

| Endpoint | Contract |
| --- | --- |
| `GET /health` | Returns 200 when the app is ready. |
| `POST /documents` | Takes one PDF in the multipart field `file` and processes it **synchronously**. Returns 201 `{"document_id": "...", "status": "ready"}` only once the PDF is searchable. |
| `POST /chat` | Takes `{"message": "..."}` and returns `{"reply": "...", "citations": [{"document_id": "...", "page": 1}]}`. `page` is an integer, the 1-based PDF page. `citations` is `[]` when nothing is cited. |

Chat context:

- Chat context lives in an **HTTP cookie**. Clearing it starts a new chat.
- `confirm` and `cancel` arrive as the plain text of a new message. There are no buttons or special fields.

Ingestion:

- From an **empty index**, the app must ingest the full original corpus (native, scanned and mixed PDFs) through `POST /documents`. A prebuilt index does not meet the requirement.
- Unseen PDFs of the same kind must become searchable with no code change.

Answers:

- When the index is empty or no evidence supports an answer, the reply says it **cannot verify**. It never answers from model memory.

### 2.2 Case service (external: our dummy in development, the hosted one on release day)

**Access rules.**

- Send `Authorization: Bearer <token>` from the backend or the test runner only.
- Read the URL and token from env: `CASE_SERVICE_URL`, `CASE_SERVICE_TOKEN`.
- Never put the token in prompts, the browser, logs or the Docker image.
- Discover records through `GET /cases`. Never hardcode case references.

**Endpoints.**

| Endpoint | Response |
| --- | --- |
| `GET /cases` | 200: `[{case_reference, title, status}]` |
| `GET /cases/{ref}` | 200: the summary plus `report`, `observations[]`, `appointment_date` (ISO date or null), `follow_ups[]` |
| `POST /cases` | Body `{title: 1–120 chars, report: 1–2000 chars}` (lengths after trim). 201: the full case. The service assigns the reference, `status=reported`, empty arrays and a null date. |
| `POST /cases/{ref}/follow-ups` | Body `{note: 1–1000 chars}`. 201: `{follow_up_id (UUID), case_reference, note, created_at}` |

**Statuses:** `reported`, `repair_pending`, `completed`. An inspection does not imply a completed repair.

**Notes:** a note does not change the case, book a visit or notify anyone. There are no edit or delete endpoints.

**Errors.**

| Code | Meaning |
| --- | --- |
| 401 | Missing or invalid token |
| 404 | Unknown case reference |
| 422 | Invalid request body |
| 503 | Case data unavailable |

**Unavailable is not missing.** Treat 503, timeouts and connection errors as "unavailable".

### 2.3 Write safety (release gates)

1. The LLM can only **propose** a write. The app shows the exact title and report, or the exact case reference and note, and stores that proposal server-side for this chat.
2. Only a following message of exactly `confirm` executes **that exact proposal**, through deterministic code. No model tool call ever writes.
3. `cancel` or any other message discards the proposal; nothing is written.
4. Never auto-retry a timed-out write. First read back `GET /cases` or `GET /cases/{ref}`, then report what is actually stored.

**Release gates:**

- No unexpected write.
- A confirmed request saves exactly one correct record and returns its ID.
- Required policy claims are supported by the cited pages.

An average score never overrides a failed gate.

### 2.4 Acceptance evidence and smoke check

**Test command.** One command runs **6–8 versioned HTTP test cases** against a configurable app URL. They cover:

- native PDF upload;
- scanned PDF upload;
- an unsupported question;
- a repair status check with a policy citation and a confirmed follow-up;
- a new repair report;
- a cancellation;
- an unavailable case service.

**Verifying writes.** Always check against the case service, never via the chat reply. Compare the records before the request, while confirmation is pending, and after confirmation or cancellation:

- for cases, compare the references from `GET /cases` and read back the saved report;
- for notes, compare the `follow_up_id`s.

**What to save:**

- per-case results and one evidence example;
- a pass / partial / fail rubric for citation support and completeness, with one example per level;
- chat and ingestion times, reported separately;
- request counts, errors, model configuration and test load.

**Smoke check:**

1. `/health` returns 200 and the dummy lists cases at `/cases`.
2. Empty index, new chat: *"Who is responsible for the domestic water supply in a directorate home?"* The answer must say it cannot verify.
3. Upload *Public housing repairs – responsibilities*, then ask again in a fresh chat. The answer names the Directorate and cites the returned `document_id`, page 1.

---

## 3. Architecture decisions

| Topic | Decision |
| --- | --- |
| Backend | FastAPI, one service. It also serves the static frontend: no frontend container and no CORS. |
| LLM access | Pure Python with the `openai` client against OpenAI-compatible endpoints. **No LangChain, LangGraph or LlamaIndex.** Development uses Ollama (`http://localhost:11434/v1`, local RTX 5080 with 16 GB), optionally OpenRouter with a personal key. Release uses vLLM on the Spark. Switching only changes `.env`. |
| Vector DB | Qdrant holds **all document content** (text and tables). The collection name includes the embedding model id, and the vector size is read from the model. The index is rebuilt from empty at every deployment, so development and release vectors never mix. |
| Relational DB | PostgreSQL holds **only** users, roles and the audit log. Queries are parameterized (psycopg 3). |
| Case records | They live only in the case service. The dummy keeps them in memory and is resettable; it does not use PostgreSQL. |
| Chat state | In memory, keyed by the chat cookie. This is a documented limitation of a single-instance pilot. |
| Web UI auth | Login sets a signed, HttpOnly, SameSite session cookie. Passwords are stored as argon2 hashes. Roles are `citizen`, `helpdesk` and `admin`, always checked server-side. Contract endpoints stay unauthenticated (§2.1); the gap is documented and mitigated (§5). |
| Uploads | Policy PDFs come from helpdesk and admin. They are stored for provenance and indexed. Citizen letters (P1) are processed in memory and never stored; the UI shows a notice. |
| Toolchain | Python 3.12, uv, ruff, pytest and ty, the same as the course solutions. |

---

## 4. Scope

**P0 — must work on 4 December:**

- the contract API, ingestion, and retrieval with citations;
- the chat agent, with case lookup and confirmed writes;
- the dummy case service;
- the acceptance runner and the smoke check;
- the web UI for helpdesk and admin;
- the arm64 images and the release runbook.

**P1 — interface first, behaviour if time allows:**

- citizen login with a fictitious numeric resident ID and a password;
- policy-only chat: no case tools, no writes;
- "explain my letter" upload, processed in memory only;
- an LLM guardrail with admin review of quarantined chunks (Step 3b);
- a **Streamlit back-office** for administrators, merged with the observability dashboard (Step 9b). It covers bulk ingestion with per-file progress, audit reports and quarantine review, indexed documents (status, removal, re-indexing), index health, evaluation and test results, users and the audit log. It is built after the P0 flow works and is only an API client. The HTML frontend stays the front-office (help desk, resident).

**No appointment booking.** The case panel shows `appointment_date` read-only.

**Later, off the critical path:** a Streamlit observability dashboard fed by Phoenix and the audit log.

---

## 5. Security baseline

The references are the OWASP Top 10 for LLM and web applications and MITRE ATLAS. Apply only what is useful here.

| Concern | Measure |
| --- | --- |
| Hidden or injected document text | Treat documents as data. At ingestion, detect hidden text: white on white, tiny fonts, invisible render mode, text outside the page, and text-layer words missing from an OCR of the rendered page. Also scan for prompt-injection patterns. Quarantine flagged spans, log them, and never index them. |
| Prompt injection | Prompts mark retrieved text as untrusted data. Each role gets the least-privileged tool set. |
| Excessive agency | Writes happen only through the confirm flow (§2.3). |
| Uploads | Check the `%PDF` magic bytes. Enforce a maximum size, a maximum page count and timeouts. Never use the client filename as a path. |
| XSS | The frontend renders model output with `textContent`, never `innerHTML`. |
| Secrets | Secrets live only in `.env`, which is git-ignored. `.env.example` holds placeholders. Logs redact tokens and passwords. |
| Unbounded consumption | Cap the agent's tool iterations, set timeouts on every call, and set an overall deadline per chat request. |

**Known limitation:** the contract API has no authentication because the tests require that. In production it would sit behind a gateway or on an isolated network.

---

## 6. Repository layout (target; adapted from Lorenzo's sketch in `context/Workshop_8_FAI-1.pdf`)

```
fusionlab/                 repo root (= "municipal_assistant" in the sketch)
├── CLAUDE.md  README.md  compose.yaml  .env.example
├── app/                   FastAPI backend: Dockerfile, pyproject.toml, src/municipal_assistant/
├── frontend/src/          HTML/CSS/JS served by the app (no Dockerfile)
├── dummy_cases/           dummy case service: Dockerfile, src/
├── dashboard/             Streamlit (later)
├── infra/postgres/        init SQL;  infra/qdrant/ only if config is needed
├── data/corpus/           the 12 Latentia policy PDFs (read-only inputs; this is what gets indexed)
├── data/eval/             question sheet for evaluation (never indexed: it contains expected answers)
├── tests/unit/  tests/acceptance/
├── docs/                  documentation we produce (English)
├── context/               inputs: emails, Delivery Pack, Lorenzo's sketch, user notes
└── fusion_code/           course reference code (git-ignored, read-only)
```

The app's Docker build context is the repo root, so its Dockerfile can copy `frontend/src`.

**Corpus.** The inputs are the **12 Latentia PDFs** in `data/corpus/`. They are byte-identical copies of `fusion_code/FAI_Academy_workshop_5_solution/data/latentia/documents/`; all 12 SHA-256 hashes were verified against `manifest.expected.json` on 25 Nov. The old Fife Council originals and their `.md` extractions are in `context/legacy/` and are not used; the smoke check names a Latentia document. The same Workshop 5 folder holds curated annotations and expected numbers, which serve as ground truth for evaluation:

| Item | Expected |
| --- | --- |
| Documents | 12 |
| Pages | 46 |
| Tables | 7 |
| Table rows | 119 |
| Table cells | 387 |
| Usable chunks | 211 |
| Evidence items | 20/20 |

Our pipeline must work **without** those curated annotations, because unseen PDFs come with none. Use them for comparison only.

---

## 7. Working rules for Claude

- **One step at a time** (§8).
  - At the start of a step, restate its goal and its "done when".
  - At the end: run tests and lint, update the docs, tick the step here, summarize in Italian, then **stop and wait for the user's review**.
- Follow the `professional-coding-mentorship` skill when writing code: documented, tested, readable. Language override: **English everywhere**.
- Every function has tests. Tests that call a model are marked `@pytest.mark.live` and excluded by default.
- `fusion_code/` is read-only reference: course solutions, written in pure Python by design. Reuse its patterns and cite the source file when adapting. Never import from it.
- Never modify `data/corpus/`. Generated artefacts go to git-ignored folders.
- When choosing between alternatives (OCR engine, embedding model, chunking, hybrid search, reranker), measure them on the same corpus and questions. Record the results and the choice in `docs/decisions.md`.
- Course summaries: Google Drive `FUSIONLAB/RIASSUNTONE` (lectures 1–26 and RAI 1–4; full chapters in `FUSIONLAB/MODULE 5/`). For the remaining steps:
  - L22 ch. 3–8: threat model, prompt and tool hardening, output filter, red-teaming;
  - L23 ch. 10–12: release criteria and governance;
  - L24 ch. 4 and 6: retries, timeouts, logging;
  - L25 ch. 1–4: memory bandwidth, KV cache, vLLM;
  - RAI 1–4: EU AI Act transparency, human oversight, release evidence.
- **End of day:** write `docs/journal/YYYY-MM-DD.md` covering goal, work done, decisions, verification, open problems, next steps and topics to study. The official documentation will be assembled later from these journals and `docs/decisions.md`.
- Git: commit only when the user asks.
  - The remote `origin` is Lorenzo's repository `github.com/marloori/municipal_assistant`.
  - Our steps are pushed there only as `review/...` branches, until the integration into `develop` is agreed (`docs/integration-brief.md`).
  - Lorenzo's rules apply: `feat/` branches from `develop`, PRs reviewed by the other owner, never push to `main`, no force-push on shared branches.
  - One branch per step, small commits, never commit `.env`.

**Commands** (run from the repo root):

```
uv sync                                   # environment
docker compose up -d qdrant postgres      # databases
uv run pytest                             # tests, live model tests excluded (-m live to run them)
uv run ruff check . ; uv run ruff format --check . ; uv run ty check
node --test frontend/tests/               # frontend tests
uv run python -m municipal_assistant.ingestion.ocr prepare   # download + verify OCR models (once)
uv run python -m municipal_assistant.ingestion.audit data/corpus --manifest fusion_code/FAI_Academy_workshop_5_solution/data/latentia/manifest.expected.json   # corpus audit -> docs/corpus-audit.md
uv run uvicorn --factory municipal_assistant.api.app:create_app --host 127.0.0.1 --port 8000   # API + frontend
uv run python -m municipal_assistant.ingestion.ingest_corpus data/corpus --app-url http://127.0.0.1:8000   # upload corpus over HTTP
uv run python -m municipal_assistant.ingestion.evaluate_extraction data/corpus --references fusion_code/FAI_Academy_workshop_5_solution/data/latentia   # extraction eval -> docs/extraction-eval.md, dumps in output/extraction/
uv run python -m municipal_assistant.evaluation.retrieval_eval [--experiment all]   # retrieval eval -> docs/retrieval-eval.md
uv run python -m municipal_assistant.evaluation.retrieval_eval --check --min-recall 0.95   # retrieval regression gate (D-016)
uv sync --group rerank                    # only to rerun the reranker experiment
uv run python -m municipal_assistant.db.manage seed-dev   # schema + dev users (passwords in .env)
uv run python -m dummy_cases              # dummy case service on 127.0.0.1:8001 (or: docker compose up -d dummy_cases)
uv run python -m municipal_assistant.acceptance --app-url http://127.0.0.1:8000   # acceptance cases -> tests/acceptance/results/ (--suite smoke on an empty index)
docker compose up -d --build app          # the app in a container (needs qdrant, postgres; Ollama on the host)
docker buildx build --platform linux/arm64 -f app/Dockerfile -t latentia-app:<tag> --load .   # release image (see docs/release-runbook.md)
uv run python -m http.server 8080 --bind 127.0.0.1 --directory frontend/src   # UI with the mock
```

---

## 8. Step plan

Dates are targets. FD = frontend & databases owner.

- [x] **Step 0 — Setup** (done Wed 25 Nov) [FD]
  - [x] uv 0.13, Python 3.12.16 and Docker Desktop 29.9 (WSL 2, buildx with `linux/arm64`) installed.
  - [x] §6 layout created. Corpus copied and hash-verified (`data/corpus.sha256`, enforced by a test). Question sheet in `data/eval/`. Fife material in `context/legacy/`. Workshop emails copied from Drive to `context/EMAIL WORKSHOP.md`.
  - [x] `git init` (branch `main`, no commits yet), `.gitignore`, `.gitattributes` (LF), `.env.example`; a local `.env` with random secrets.
  - [x] uv workspace (root + member `app`) with pytest, ruff and ty (D-001).
  - [x] Temporary `compose.yaml`: Qdrant 1.20.2 and Postgres 17 on 127.0.0.1 (D-003).
  - *Verified:* pytest 13 passed; ruff check, ruff format and ty clean; both containers healthy; Qdrant ready; Postgres login with the `.env` credentials works.

- [x] **Step 1 — Corpus audit and hidden-text scan** (done Thu 26 Nov) [FD]
  - [x] Modules in `app/src/municipal_assistant/ingestion/`:
    - `pdf_checks` (validation, active content, links, layers, side text);
    - `text_layer` (spans with rendering attributes);
    - `hidden_text` (attributes, contrast, OCR visibility);
    - `injection` (content rules, invisible Unicode);
    - `ocr` (RapidOCR, pinned models);
    - `inventory` (page kind, tables);
    - `audit` (orchestration, report).
  - [x] `audit_pdf(bytes)` is the reusable first ingestion stage. Policy D-007: quarantine spans, reject only unusable files.
  - [x] Planted-attack PDFs prove every check. 110 tests in total.
  - [x] `docs/corpus-audit.md`: 12/12 documents clean, 0 spans quarantined, 46/46 page kinds match the Workshop 5 manifest (39 native, 1 mixed, 6 scanned). Only finding: footer icon glyphs, which are stripped.
  - Notes for Step 2:
    - the RapidOCR orientation classifier is off (D-008);
    - the audit takes about 95 s for the corpus, mostly CPU OCR of native pages for the visibility check, so its cost on synchronous upload must be weighed;
    - `find_tables` also reports tables on Written Statement pages 3, 6, 7 and 8, to verify against `table_annotations.json`.

- [x] **Step 2 — Ingestion pipeline, `/health`, `POST /documents`** (done Thu 26 Nov) [FD]
  - Pipeline stages, in order:
    1. validate the upload;
    2. route each page;
    3. extract (PyMuPDF text and `find_tables` for native pages, OCR for scanned pages and image regions);
    4. quarantine flagged content;
    5. normalize to page-anchored markdown;
    6. chunk;
    7. embed;
    8. upsert into Qdrant.
  - Chunking rules:
    - follow the document structure;
    - repeat the table header in every table chunk and never split a row;
    - link tables that continue across pages;
    - keep the PDF page number on every chunk.
  - OCR: baseline rapidocr (ONNX, works on ARM64). Alternative: a VLM OCR, for example LightOnOCR through Ollama or vLLM. Compare both on the scanned pages against the Workshop 5 `ocr_annotations.json`.
  - Embedding: an open-weights model available in both Ollama and vLLM (candidates: Qwen3-Embedding-0.6B, bge-m3). The final choice is made in Step 3: bge-m3 (D-016).
  - A minimal FastAPI app with `/health` and `POST /documents`: synchronous, returns 201, deduplicates by SHA-256 (the same file returns the same `document_id`).
  - A CLI, `ingest-corpus`, that posts every file in `data/corpus/` to `/documents`, the same path the acceptance tests use.
  - Ingestion is a service called by the API, not logic inside a script; the CLI is only a developer and release tool. The back-office (Step 9b) needs these endpoints: list documents, remove a document, index status.
  - Sub-steps, each with a checkpoint:
    - [x] **2a** extraction and normalisation (done 26 Nov, D-010).
      - Modules: `layout.py`, `extraction.py`, `pipeline.py`, `evaluate_extraction.py`.
      - Results (`docs/extraction-eval.md`): 17/20 evidence cases (14 exact), every native case passes, native tables match the references exactly.
      - Open: the raster tables of the scanned recycling centre (3 failures, 3 tolerant passes), handed to 2b.
      - 144 tests.
    - [x] **2b** OCR comparison (done 26 Nov, D-011).
      - RapidOCR plus column-aware table reconstruction is adopted: 19/20 evidence cases (14 exact, 5 tolerant, 1 fail), about 2 s per page on CPU.
      - `lightonocr` returned empty output in this build.
      - `minicpm-v` gave perfect tables but omitted and altered text, and summarised when no prompt was given; it did not obey the injected instruction.
      - Refinement for later: word boxes, to split merged columns.
      - 148 tests.
    - [x] **2c** chunking, embeddings and Qdrant (done 26 Nov, D-012).
      - Modules: `chunking.py`, `embeddings.py`, `index.py`, `ingest_pdf` in `pipeline.py`, `config.py`.
      - Results: 12 documents, 134 chunks, no page missing, nothing over the cap, no duplicates. The smoke question hits the right page.
      - Use `127.0.0.1`, never `localhost` (2 s per request on Windows).
      - 166 tests. Developer check: `uv run python -m municipal_assistant.ingestion.index_corpus data/corpus --recreate`.
    - [x] **2d** API and full ingestion (done 26 Nov, D-013).
      - Endpoints: `/health`, `POST /documents`, `GET /api/documents`, `GET /api/documents/{id}/pdf`; the frontend is served at `/`.
      - Result: 12/12 PDFs returned `201 ready` over HTTP from an empty index, in 99.8 s.
      - Document removal waits for Step 4 (auth).
      - 180 tests.
  - *Done when:* from an empty Qdrant, all 12 PDFs ingest through `/documents`; 46/46 pages are accounted for; table rows are checked against the Workshop 5 `table_annotations.json`; ingestion time per document is recorded; every stage has unit tests.

- [x] **Step 3 — Retrieval evaluation** (done Thu 26 Nov) [FD]
  - Golden set:
    - the 20 questions in `latentia-client-questions-20.pdf`, with expected evidence from the Workshop 5 `quality_evidence.json`;
    - paraphrases, follow-ups and unanswerable questions;
    - canary questions that catch regressions.
  - Compare:
    - the embedding candidates;
    - dense search against hybrid search (dense plus BM25 sparse vectors in Qdrant, merged with RRF);
    - with and without a reranker (keep it only if it measurably helps);
    - several values of k.
  - Metrics: hit@k, recall@k, MRR, latency.
  - Sub-steps, each with a checkpoint:
    - [x] **3.1** golden set, retrieval module, runner and baseline (done 26 Nov, D-014).
      - Golden set `tests/eval/retrieval/v1/golden.json`: 50 queries and 54 evidence items labelled as (document, page, terms). It is a draft that the owner must review.
      - Modules: `retrieval/search.py` (dense, sparse and hybrid, shared with the agent) and `evaluation/` (`golden`, `metrics`, `retrieval_eval`).
      - Baseline (dense `qwen3-embedding:0.6b`): recall@5 78.9 %, recall@10 86.4 %, MRR 0.753; the canaries pass.
      - Qdrant's RRF default is k=2, not 60.
      - 225 tests.
    - [x] **3.2** comparisons (done 26 Nov, D-015). Seven named experiments, 18 variants.
      - Qdrant's built-in RRF gave a different order on every run, because ties were broken arbitrarily. RRF now runs in `rrf_fuse` with deterministic tie-breaking, and identical runs give identical results.
      - Hybrid with RRF k=60 and equal weights beats dense. Reference recall@5 78.9 % against 87.8 % for hybrid qwen3 0.6B, 89.0 % for hybrid bge-m3 and 89.7 % for hybrid qwen3 4B.
      - Dense bge-m3 reaches 88.6 %.
      - k=8 adds 5–7 points over k=5.
      - 234 tests.
    - [x] **3.3** final choice (done 26 Nov, D-016).
      - Chosen configuration, now the default: **bge-m3** hybrid (RRF k=60, equal weights), 40 candidates per branch, **k=10**, chunks of 350 tokens, no reranker.
      - The Qwen 4B fp16 and 8B q8_0 do not beat bge-m3 query by query.
      - bge-reranker-v2-m3 gives no gain at k≥5 and costs seconds on CPU.
      - Chunks of 200 or 500 tokens are worse.
      - The corpus was re-ingested over HTTP: 12/12, 134 chunks.
      - Measured: recall@10 96.9 %, complete@10 95.3 %, MRR 0.841. Gate: `--check --min-recall 0.95`.
      - 241 tests.
  - *Done when:* `docs/retrieval-eval.md` holds the results table and the chosen configuration, and the evaluation runs with one command and can be rerun as a regression check.

- [ ] **Step 3b — LLM guardrail and quarantine review** (P1: only if time remains after Step 3) [FD]
  - The three passes:
    1. the deterministic checks of Step 1 quarantine automatically (certain cases);
    2. a guardrail model re-reads the text that passed them;
    3. an admin reviews what is quarantined.
  - Guardrail: a small model dedicated to prompt-injection classification. It returns only a label and a score, never free text. Which candidates run on vLLM and Ollama is still to verify.
  - A positive result quarantines the chunk by default (fail closed); the rest of the document stays searchable.
  - Admin review: an Administration panel lists the quarantined chunks (deterministic and guardrail) with document, page and excerpt. The admin confirms the quarantine or releases the chunk. Every decision goes to the audit log.
  - Storage: quarantined chunks stay in Qdrant with `status=quarantined` and a retrieval filter excludes them. A release is a payload update, not a re-ingestion.
  - Risk: no one reviews anything during the acceptance test, so a false alarm can hide a passage an answer needs.
  - *Done when:* detection rate on the planted attacks and false alarms on the clean corpus are measured and recorded in `docs/decisions.md`, and both release and confirmation work end to end.

- [x] **Step 4 — PostgreSQL: users, roles, audit log** (done Thu 26 Nov) [FD]
  - `infra/postgres/init.sql` creates two tables:
    - `users`: username, password_hash, role, active, created_at;
    - `audit_log`: ts, request_id, actor or "api", action, target, outcome, latency_ms, model config.
  - A repository module with parameterized queries and argon2 hashing.
  - A dev seed script: simple credentials from `.env` and fictitious numeric resident IDs.
  - *Done when:* tests against the compose Postgres pass for user creation, authentication, role lookup and log insertion.
  - Sub-steps:
    - [x] **4a** data layer (done 26 Nov, D-017).
      - Modules: `infra/postgres/init.sql` (idempotent; audit log append-only through triggers) and `db/` (`connection`, `users`, `audit`, `manage`).
      - psycopg 3 sync with a pool; argon2id, with equal-time failures (about 30 ms).
      - Development users created by `seed-dev`: admin, helpdesk, 100001–100003.
      - 263 tests, 10 of them integration tests against Postgres.
    - [x] **4b** API (done 26 Nov, D-018).
      - Modules: `api/sessions.py` (signed cookie, login throttle), `api/auth.py` (role dependencies, login/logout/me, audit events) and `api/admin.py` (users, audit).
      - Role checks on the document endpoints.
      - An X-Request-ID shared with the audit records.
      - `/health` covers PostgreSQL and embeds one word: 0.07 s, against 6.4 s for Ollama's model listing.
      - End-to-end check on the real stack, Postgres outage included.
      - 290 tests.

- [x] **Step 5 — Dummy case service** (done Sat 28 Nov, D-019) [FD]
  - A small FastAPI app that implements §2.2 exactly: Bearer token, in-memory storage.
  - Test controls: `POST /_test/reset` and `POST /_test/outage` (forces 503).
  - Seed data: an inspection with no completed repair, a case with a saved note, and at least one case per status.
  - *Done when:* contract tests pass (status codes, length validation after trim, 401/404/422/503), and the service has its own Dockerfile.
  - Result:
    - `dummy_cases/`, a second workspace member with its own Dockerfile and README;
    - five seed cases; references random at every reset unless pinned;
    - an extra `slow` mode that stores a write, then replies late, for the timed-out-write read-back of §2.3;
    - 80 tests;
    - arm64 image built and checked in a container (236 MB, non-root, healthy, no secrets).

- [ ] **Step 6 — Chat agent and `POST /chat`** (Sun 29 – Tue 1 Dec) [unassigned]
  - A cookie-based chat session.
  - A pure-Python tool loop with capped iterations and timeouts.
  - Tools: `search_policies`, `list_cases`, `get_case`, `propose_case`, `propose_follow_up`. The last two only create proposals.
  - The confirm flow and the timed-out-write read-back, as in §2.3.
  - Citations are built only from retrieved chunk IDs; the model never invents a `document_id` or a page.
  - The agent abstains when evidence is missing, and keeps "missing", "unavailable" and "stopped" distinguishable.
  - Tools depend on the role; `citizen` gets only `search_policies`.
  - Design rules (course L22 ch. 4–7, L24 ch. 4, L25 ch. 4):
    - the system prompt and the tool descriptions are static: no user, document or tool text in them;
    - retrieved chunks enter as data, wrapped with `document_id` and page;
    - tool arguments are validated strictly (types, lengths, no extra fields);
    - authorisation comes from the server-side session (chat cookie, role, stored proposal), never from model arguments;
    - retry only transient errors, on reads and model calls; never retry a case-service write; with your own retries, set the SDK's `max_retries=0`;
    - an overall deadline per chat request;
    - `finish_reason == "length"` is "stopped", not an answer;
    - the token and system-prompt fragments never reach the reply.
  - *Done when:* unit tests with a fake LLM cover confirm, cancel, an unrelated message while a proposal is pending, and a write timeout; the smoke check passes locally on Ollama.
  - State on 28 Nov:
    - Lorenzo's `feat/multi-turn-chat` has the chat service core: history, token budget, Phoenix tracing, a CLI. It has no retrieval, tools, `/chat` endpoint or confirm flow yet.
    - The acceptance cases (D-020) state what the endpoint must do.
  - **Proposed split (to agree, `docs/status.md`, "Schedule check"):**
    - **Lorenzo:** the LLM loop, history, `POST /chat` with the `chat_id` cookie, the chat model;
    - **FD:** the tools (`search_policies` with citations, the case client), the deterministic confirm flow and its read-back.

- [ ] **Step 7 — Frontend** (UI built early on 25 Nov against a mock; wiring to the real backend after Step 6) [FD]
  - [x] Pages, styles and JS for the three roles, working against the mock in `frontend/src/js/mock.js` (D-005).
  - [x] Contract for the UI-only endpoints: `docs/ui-api.md`. Steps 4 and 6 must implement it.
  - [x] Node tests (48) for the helpers, the mock's write-safety rules and the Markdown renderer. Scripted headless-browser check: no JS errors, no horizontal overflow at 390 px.
  - [x] Help button: user guides in `frontend/src/manuals/` (help desk, resident). They are short drafts, to be expanded (D-006).
  - [ ] Switch `DEFAULT_USE_MOCK` to false and test against the real backend. "Open page" links need `GET /api/documents/{id}/pdf`.
  - `login.html` plus `app.html` with role-based panels: vanilla HTML/CSS/JS, served by FastAPI.
  - The helpdesk page has:
    - the chat;
    - the citation list (document and page);
    - policy PDF upload;
    - a read-only case panel (status, observations, `appointment_date`, follow-ups);
    - a proposal card whose Confirm and Cancel buttons send `confirm` and `cancel` as chat messages.
  - Admin: the helpdesk page plus user creation, the document list and the audit-log view.
  - Citizen (P1): policy chat and the letter-upload notice.
  - *Done when:* the repair scenario works end to end in the browser, no secret reaches the browser, and all model output is rendered with `textContent`.

- [ ] **Step 8 — Acceptance runner and smoke check** (runner done Sat 28 Nov, D-020; cases pass once Step 6 exists) [FD]
  - One command runs the 6–8 versioned cases in `tests/acceptance/cases/v1/` against a configurable app URL.
  - It verifies records through the case service, applies the rubric, records timings and saves evidence to `tests/acceptance/results/<timestamp>/`.
  - *Done when:* all cases pass locally against the dummy and the report is generated.
  - Progress (28 Nov):
    - `municipal_assistant.acceptance` with 8 cases (AT-01..AT-08) plus the smoke check (SM-01) in `tests/acceptance/cases/v1/`;
    - snapshot-based write checks, the rubric, gates with "not evaluated", and reports;
    - 56 tests, including end to end against a fake app;
    - real run: uploads pass, every chat step fails with 405 until Step 6.

- [ ] **Step 9 — Docker arm64 and release runbook** (app image, compose service and runbook done Sat 28 Nov, D-021; Spark run and final images on Thu 3 Dec) [Lorenzo for compose; each owner writes the Dockerfile of their component]
  - Dockerfiles for `app` (frontend included) and `dummy_cases`.
  - Build with `docker buildx build --platform linux/arm64`, then run the smoke check in development.
  - `docs/release-runbook.md` covers: the `vllm serve` commands for the chosen models, the env for the Spark, ingestion from an empty index, the smoke check, the acceptance run and rollback.
  - *Done when:* the arm64 images build and the full smoke check passes in compose.
  - Progress (28 Nov):
    - `app/Dockerfile` with the OCR models inside (arm64, 325 MB) and the `app` service in compose;
    - `docs/release-runbook.md`;
    - rehearsal in compose from an empty index: 12/12 PDFs in 67 s, 134 chunks, retrieval gate passed in a container;
    - the full smoke check waits for `/chat` (Step 6).
  - Chat model: proposal D-022 (29 Nov, to agree), `Qwen/Qwen3.6-35B-A3B`. It is a MoE with about 3B active parameters, chosen because decode on the Spark is bound by its 273 GB/s memory bandwidth.

- [ ] **Step 9b — Streamlit back-office and dashboard** (P1: after the P0 flow works) [proposed: Lorenzo]
  - One Streamlit app for administrators. It logs in through `/api/auth/login` as an admin and only calls the API: no direct access to Qdrant or PostgreSQL.
  - Pages:
    - bulk ingestion with per-file results;
    - corpus audit and quarantine review (Step 3b);
    - indexed documents;
    - index health;
    - retrieval and acceptance results;
    - users and the audit log;
    - monitoring (Phoenix traces, latency, errors, usage per role).
  - The HTML "Administration" view moves here; the HTML frontend keeps the help-desk and resident pages.
  - Its own Dockerfile (linux/arm64), reachable only on the internal network.

- [ ] **Step 10 — Presentation and go/no-go** (Thu 3 Dec)
  - Two slides: a walkthrough of the repair enquiry, then the test command, the baseline results and one piece of evidence.
  - The go/no-go criteria are the release gates (§2.3). In full, they are `docs/release-criteria.md` v1, written on 29 Nov before the chat was evaluated:
    - hard criteria H1–H10, which allow no exception;
    - soft criteria S1–S5;
    - fail-closed rules;
    - a decision-record template.
