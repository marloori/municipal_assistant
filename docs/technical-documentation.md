# Latentia Municipal Assistant — Technical documentation

**Version:** draft 0.2, 2 December 2026. **Status:** every P0 step is built; it is completed step by step until the release on Friday 4 December 2026. **Diagrams:** [architecture](journal/diagrams/workflow-1-architecture.png), [the repair scenario](journal/diagrams/workflow-2-repair-scenario.png), [the release](journal/diagrams/workflow-3-release.png).

**Audience:** reviewers of the project and the engineers who maintain it. A plain-language companion is [user-manual.md](user-manual.md); the pipeline told as a story is [rag-for-dummies.md](rag-for-dummies.md).

**How to read it:**
- Sections 1–5 keep the numbering of the project brief, so a reference such as "§2.3" in code comments points to the same section here.
- Each section states what is **built**, **partly built** or **not built yet**.
- Every design choice links to its decision record (D-0xx) in [decisions.md](decisions.md), which holds the alternatives and the measurements.

---

## 1. Purpose and scope

The system is a front-desk assistant for the Civic Services of **Latentia**, a fictional municipality whose policy documents are adapted from Fife Council. It answers staff questions from the municipality's policy PDFs, with page citations, and checks housing-repair cases in an external case service.

**Core scenario (housing repairs).** A resident asks whether their repair is finished. The staff member uses the assistant to:

1. check what actually happened: an inspection is not a completed repair;
2. state what is still unknown;
3. point to the applicable policy, with citations;
4. only after explicit confirmation, leave a note for the repairs team or open a new case.

When the assistant cannot check the record or find the guidance, it says so. It never gives an assurance it cannot back.

**Release.** Friday 4 December 2026, on a shared NVIDIA DGX Spark (`linux/arm64`). The language and embedding models are served there by vLLM. The sequence is a 5-minute presentation, then the deployment, then the acceptance tests rerun against the hosted services. A no-go must be explained as clearly as a go.

**Team.**

| Area | Owner |
| --- | --- |
| Ingestion, retrieval, PostgreSQL, Qdrant, web UI, dummy case service, acceptance runner, app image, runbook | Frontend and databases owner |
| Repository, compose, chat service core, chat evaluation with Phoenix | Lorenzo |
| Chat agent with tools and the confirm flow (Step 6), slides | to agree |

## 2. Requirements (Delivery Pack)

These requirements come from the client's Delivery Pack and are not negotiable.

### 2.1 Endpoints the app must expose

The acceptance tests call these endpoints **without signing in**, so they stay unauthenticated.

| Endpoint | Contract |
| --- | --- |
| `GET /health` | 200 when the app is ready. |
| `POST /documents` | One PDF in the multipart field `file`, processed **synchronously**. 201 `{"document_id": "...", "status": "ready"}` only once the PDF is searchable. |
| `POST /chat` | `{"message": "..."}` → `{"reply": "...", "citations": [{"document_id": "...", "page": 1}]}`. `page` is the 1-based PDF page; `citations` is `[]` when nothing is cited. |

- **Chat context** lives in an HTTP cookie; clearing it starts a new chat.
- **`confirm` and `cancel`** arrive as the plain text of a new message. There are no buttons or special fields in the contract.
- **Ingestion from an empty index:** the full original corpus (native, scanned and mixed PDFs) is ingested through `POST /documents`; a prebuilt index does not count. Unseen PDFs of the same kind must become searchable with no code change.
- **No answer from model memory:** when the index is empty or no evidence supports an answer, the reply says it **cannot verify**.

### 2.2 Case service

The case service is external: our dummy in development, the hosted one on release day.

- The backend (or the test runner) sends `Authorization: Bearer <token>`. The URL and the token come from `CASE_SERVICE_URL` and `CASE_SERVICE_TOKEN`.
- The token never appears in prompts, the browser, logs or images.
- Records are discovered through `GET /cases`; case references are never hardcoded.

| Endpoint | Response |
| --- | --- |
| `GET /cases` | 200: `[{case_reference, title, status}]` |
| `GET /cases/{ref}` | 200: the summary plus `report`, `observations[]`, `appointment_date` (ISO date or null), `follow_ups[]` |
| `POST /cases` | Body `{title: 1–120 chars, report: 1–2000 chars}`, lengths after trimming. 201: the full case, with a reference assigned by the service, `status=reported`, empty arrays and a null date. |
| `POST /cases/{ref}/follow-ups` | Body `{note: 1–1000 chars}`. 201: `{follow_up_id (UUID), case_reference, note, created_at}` |

- **Statuses:** `reported`, `repair_pending`, `completed`. An inspection does not imply a completed repair.
- **Notes:** a note does not change the case, book a visit or notify anyone. There are no edit or delete endpoints.
- **Errors:** 401 missing or invalid token; 404 unknown reference; 422 invalid body; 503 case data unavailable.
- **Unavailable is not missing:** 503, timeouts and connection errors mean "unavailable", never "not found".

### 2.3 Write safety (release gates)

1. The language model can only **propose** a write. The app shows the exact title and report, or the exact case reference and note, and stores that proposal server-side for this chat.
2. Only a following message of exactly `confirm` executes **that exact proposal**, through deterministic code. No model tool call ever writes.
3. `cancel`, or any other message, discards the proposal; nothing is written.
4. A timed-out write is never retried automatically. The app first reads back `GET /cases` or `GET /cases/{ref}`, then reports what is actually stored.

**Release gates:**
- no unexpected write;
- a confirmed request saves exactly one correct record and returns its ID;
- required policy claims are supported by the cited pages.

An average score never overrides a failed gate.

### 2.4 Acceptance evidence and smoke check

- **One command** runs 6–8 versioned HTTP test cases against a configurable app URL. They cover:
  - native and scanned PDF uploads;
  - an unsupported question;
  - a repair status check with a policy citation and a confirmed note;
  - a new repair report;
  - a cancellation;
  - an unavailable case service.
- **Writes are verified in the case service,** never through the chat reply. The runner compares the records before the request, while confirmation is pending, and after confirmation or cancellation.
- **Saved evidence:**
  - per-case results and one evidence example;
  - a pass / partial / fail rubric for citation support and completeness;
  - chat and ingestion times, reported separately;
  - request counts, errors, the model configuration and the test load.
- **Smoke check:**
  1. `/health` 200, and the case service lists cases.
  2. Empty index, new chat: *"Who is responsible for the domestic water supply in a directorate home?"* The answer says it cannot verify.
  3. Upload *Public housing repairs – responsibilities*, then ask again in a fresh chat. The answer names the Directorate and cites the returned `document_id`, page 1.

## 3. Architecture

### 3.1 Components

The full picture, with every data flow: [workflow-1-architecture.png](journal/diagrams/workflow-1-architecture.png) (PNG and SVG in `docs/journal/diagrams/`, regenerated by `make_diagrams.py`).

```
                      browser (help desk, admin, resident)      acceptance runner
                                    |                                  |
                                    v                                  v
  +---------------------------------------------------------------------+
  |  app  (FastAPI, one service; also serves the static frontend)       |
  |                                                                     |
  |  contract: /health  POST /documents  POST /chat                     |
  |  UI-only:  /api/auth/*  /api/notice*  /api/documents*  /api/cases/* |
  |            /api/admin/users  /api/admin/audit  /api/admin/quarantine|
  |            POST /api/letters/explain (in memory, never stored)      |
  |                                                                     |
  |  ingestion pipeline (withheld passages) --> retrieval --> agent     |
  |  confirm flow (deterministic code) --> case client                  |
  +-----+-------------+-------------+---------------+-------------------+
        |             |             |               |
        v             v             v               v
     Qdrant       PostgreSQL     vLLM / Ollama    case service
   (all document  (users, roles, (chat model,     (dummy in dev,
    content,      audit log,     bge-m3)           hosted on the day)
    withheld      notice acks)
    passages)
```

### 3.2 Technology choices

| Topic | Choice | Record |
| --- | --- | --- |
| Backend | FastAPI, one service, which also serves the frontend: no frontend container, no CORS | D-013 |
| Language models | Pure Python with the `openai` client against OpenAI-compatible endpoints; no LangChain, LangGraph or LlamaIndex. Ollama in development, vLLM on the Spark; switching changes only `.env` | — |
| Vector store | Qdrant holds all document content (text and tables). The collection name includes the embedding model, and the index is rebuilt from empty at every deployment | D-012 |
| Relational store | PostgreSQL holds only users, roles, the audit log and the notice acknowledgements. Parameterised queries, psycopg 3, synchronous | D-017, D-023 |
| Case records | Only in the case service. The dummy keeps them in memory | D-019 |
| Chat state | In memory, keyed by the chat cookie: a documented limit of a single-instance pilot | — |
| Web UI | Vanilla HTML, CSS and JavaScript; strict Content-Security-Policy; text-only DOM | D-005 |
| Toolchain | Python 3.12, uv workspace, ruff, pytest, ty; Node's built-in test runner for the frontend | D-001 |

### 3.3 Main flows

**Ingestion** (built). Upload → safety audit → per-page routing → extraction (text layer and tables, or OCR) → quarantine of flagged spans → page-anchored Markdown → chunks → dense and sparse vectors → Qdrant. Details in section 6.

**Question** (built, section 8). Message → agent loop with tools (`search_policies`, `list_cases`, `get_case`) → a strict JSON answer → reply. Citations are built only from the retrieved chunks' `document_id` and `page`, never from model text. Message by message: [workflow-2-repair-scenario.png](journal/diagrams/workflow-2-repair-scenario.png).

**Write** (built, D-026). The agent calls `propose_case` or `propose_follow_up` → the app stores the exact proposal for this chat and shows it → the next message is exactly `confirm` → deterministic code calls the case service once → the reply contains the new reference or `follow_up_id`. Any other message discards the proposal.

**Withheld content** (built, D-043). Text that the safety audit quarantines is stored as withheld passages that no search sees. The uploader is told that part was refused; an administrator releases or rejects each passage in the Administration view. Every step is audited, without the passage text.

**LLM guardrail** (built, off by default, D-050). With `GUARDRAIL_ENABLED=true`, the chat model rates every chunk that passed the safety audit (a fixed prompt, a strict JSON label and score, the chunk escaped as data). A flagged chunk, or one the model could not rate (fail closed), becomes a withheld passage with the check `guardrail.injection` or `guardrail.unrated`, reviewed like the others.

**Letters** (built, D-048). "Explain my letter" (residents) and "Explain a letter" (staff) read a PDF in memory with the upload's safety checks and OCR, attach its text to the chat for follow-up questions, and never store it. Blocked content never reaches the model; staff are warned, residents are not, and the administrator sees every attempt in the audit log (`letter_flagged`).

**Release** (D-047). `python3 scripts/release.py` runs the runbook's steps in order on the Spark: check, configure, models, app, smoke, acceptance, logs. See [workflow-3-release.png](journal/diagrams/workflow-3-release.png).

## 4. Scope and status

**P0, must work on 4 December:** the contract API, ingestion and retrieval with citations; the chat agent with case lookup and confirmed writes; the dummy case service; the acceptance runner and the smoke check; the web UI for help desk and admin; the arm64 images and the release runbook.

**P1, if time allows:** citizen features (policy-only chat, "explain my letter": built, D-048), an LLM guardrail with quarantine review (Step 3b: built, off by default, D-043 and D-050), a Streamlit back-office (Step 9b).

| Step | Content | Status (2 Dec) |
| --- | --- | --- |
| 0 | Setup | built |
| 1 | Corpus audit and hidden-text scan | built (D-007, D-008) |
| 2 | Ingestion pipeline, `/health`, `POST /documents` | built (D-010 to D-013) |
| 3 | Retrieval evaluation | built (D-014 to D-016) |
| 3b | LLM guardrail, quarantine review | review built (D-043); LLM guardrail built, off by default (`GUARDRAIL_ENABLED`), measured: 0/134 false alarms on the corpus, 9/10 attacks that pass the deterministic checks caught (D-050) |
| 4 | PostgreSQL: users, roles, audit log; sign-in | built (D-017, D-018) |
| 5 | Dummy case service | built (D-019) |
| 6 | Chat agent and `POST /chat` | built, 6a–6f (D-025 to D-031, D-033); runs on vLLM unchanged (D-045). The phase-2 repeat of D-045 is measured: switch `CHAT_PHASE2_HISTORY`, `false` recommended for the release, to agree (D-049) |
| 7 | Web UI | on the real backend (Step 7b, D-033); AI notice (D-023); withheld-content review and the hold-to-reveal password button (D-043); 'Explain my letter' (residents) and 'Explain a letter' (staff), read in memory and attached to the chat (D-048) |
| 8 | Acceptance runner and smoke check | built (D-020); GO on Ollama (D-033, D-040) and on local vLLM with Qwen3.5-9B, 8/8 twice (D-045) |
| 9 | arm64 images and release runbook | built up to the run on the Spark (D-021, D-041); vLLM tested locally and the runbook fixed (D-045); fallback models (D-046); release installer (D-047) |
| 9b | Streamlit back-office | P1, deferred |
| 10 | Presentation and go/no-go | criteria written (`release-criteria.md` v1); workflow diagrams for the slides (`docs/journal/diagrams/`) |

## 5. Security and compliance

The references are the OWASP Top 10 for LLM and web applications, and MITRE ATLAS; only what is useful here is applied.

| Concern | Measure | Status |
| --- | --- | --- |
| Hidden or injected document text | Documents are data. At ingestion the audit detects white-on-white text, tiny fonts, invisible render mode, text outside the page, and text-layer words missing from an OCR of the rendered page; it also scans for prompt-injection patterns. Flagged spans are quarantined and never indexed unless an administrator releases them (D-007, D-043). Content rules read the page text twice, as written and with line breaks as spaces, so an instruction wrapped over lines is caught; a match quarantines its whole sentence, and multi-line text runs are split per line so that nothing else is lost (D-042); the sentence never crosses a paragraph, so a letterhead or footer drawn just before an injection stays indexed (D-044). Proven on the test uploads in `data/test-uploads/` (6 planted attacks on three levels, 10 clean files). **Review (D-043):** quarantined text is stored as withheld passages (Qdrant, `status=quarantined`, never searched); the uploader is told that part was refused, and the administrator reads each passage in the Administration view and releases or rejects it. Every step is audited, without the passage text | built |
| Prompt injection | Prompts mark retrieved text as untrusted data; each role gets the least-privileged tool set | Step 6 |
| Excessive agency | Writes only through the confirm flow (§2.3) | Step 6 |
| Uploads | `%PDF-` signature, at most 25 MB and 300 pages; the client file name is never used as a path; uploads are processed one at a time; processing one upload is limited to `INGEST_MAX_S` (180 s by default), checked before each page, before embedding and before indexing, so a document over the limit is refused with 422 and nothing indexed | built (D-024) |
| XSS | Model output and documents are rendered with `textContent` or text nodes, never `innerHTML`; strict CSP with no inline code | built |
| Secrets | Only in `.env` (git-ignored); images contain no `.env` (tested); the acceptance runner records requests without headers. **Every log record of the process is redacted when it is created** (`log_redaction.py`, installed by `create_app` and by the acceptance runner): the values of all `SecretStr` settings, plus credential shapes (`Bearer`, `sk-…`, `password=…`, a password in a URL, cookie headers), tracebacks included. Spans exported by tracing are not logs: `TRACE_HIDE_PAYLOADS` covers them | built (D-024) |
| Sessions | Signed HttpOnly, SameSite=Strict cookie; role re-read from PostgreSQL on every request; argon2id passwords; 5 failed sign-ins in 15 min give 429 (D-018) | built |
| Unbounded consumption | Capped tool iterations, timeouts on every call, a deadline per chat request | Step 6 |

**Known limitation:** the contract API has no authentication, because the tests require that. In production it would sit behind a gateway or on an isolated network.

### 5.1 AI and data-protection compliance (D-023)

- **AI Act Art. 50(1) and 50(5),** applicable from 2 Aug 2026, not moved by the Digital Omnibus (Regulation (EU) 2026/1744). Every user acknowledges an information notice before the first use and again for every new version.
- **The disclosure stays visible during use:** a permanent "AI system" line above the message box, and an "AI-generated · check the cited pages" label on every assistant message.
- **Acknowledgement, not consent:** the legal basis is the public task (GDPR Art. 6(1)(e); Recital 43).
- **What is stored:** user, notice version, SHA-256 of the texts shown, and time, in an append-only table. No IP address or user agent.
- **Open for the legal office:**
  - the final text;
  - the contacts of the controller and the Data Protection Officer;
  - the retention periods;
  - the Art. 6(3) assessment: the assistant informs and decides nothing, so it should fall outside Annex III point 5(a);
  - the labour-law aspect of the staff audit log (Italian Law 300/1970, Art. 4).

## 6. Ingestion pipeline (built)

Code: `app/src/municipal_assistant/ingestion/`. Entry point `ingest_pdf` in `pipeline.py`, called by `POST /documents`.

| Stage | Module | What it does |
| --- | --- | --- |
| 1. Validate | `pdf_checks` | Rejects only unusable files: empty, over 25 MB, no `%PDF-`, unparseable, encrypted, 0 or over 300 pages (D-007). Reports active content, links and side text, which are never executed or indexed |
| 2. Audit | `audit`, `text_layer`, `hidden_text`, `injection`, `ocr` | Hidden-text and injection checks per span; invisible characters stripped; flagged spans quarantined |
| 3. Route | `inventory` | Classifies each page as native, scanned or mixed |
| 4. Extract | `layout`, `extraction`, `ocr` | Native pages: PyMuPDF text and `find_tables`. Scanned pages and image regions: RapidOCR (ONNX, works on ARM64), with tables rebuilt from the OCR boxes (D-010, D-011) |
| 5. Normalise | `pipeline` | Page-anchored Markdown with section paths |
| 6. Chunk | `chunking` | Never across a heading or a page; 350 estimated tokens, 12 % overlap; tables by rows with the header repeated, a row never split (D-012) |
| 6b. Guardrail (optional) | `guardrail` | Off by default. The chat model rates each chunk; flagged or unrated chunks are withheld for review (D-050) |
| 7. Embed | `embeddings` | Dense: bge-m3 through the OpenAI-compatible endpoint. Sparse: BM25 term frequencies computed locally, IDF applied by Qdrant |
| 8. Index | `index` | Collection `chunks__<model>` with named vectors `dense` and `bm25`; provenance in each payload; only `status=active` is searched |

- **Document id:** `doc-` plus the first 16 hex digits of the file's SHA-256. The duplicate check runs first, so a repeated upload returns at once.
- **The original PDF** is stored for the "open the cited page" links, at `storage/documents/<document_id>.pdf`.
- **Time limit** (D-024): `INGEST_MAX_S`, 180 s by default, counted from the moment the upload holds the ingestion lock. It is cooperative: checked before each page of the audit, before embedding and before indexing. One slow page always finishes, so the limit can be exceeded by the time of that page. Over the limit, `POST /documents` answers 422 with a clear message, nothing is indexed or stored, and the audit log records `rejected:timeout`.

**Measured:**

| Measure | Result | Record |
| --- | --- | --- |
| Corpus audit (12 PDFs) | 12/12 clean, 0 spans quarantined; 46/46 page kinds match the reference (39 native, 1 mixed, 6 scanned) | D-007, `corpus-audit.md` |
| Extraction against the Workshop 5 references | 19/20 evidence cases (14 exact, 5 tolerant, 1 fail) | D-011, `extraction-eval.md` |
| Index | 12 documents, 134 chunks, no page missing, no duplicates | D-012 |
| Ingestion from an empty index, over HTTP | 12/12 `201 ready` in 67 s (compose rehearsal); about 2 s per scanned page of OCR on CPU | D-021 |
| The corpus under the time limit (development PC) | 12/12 ready, 134 chunks, none timed out; slowest document 29.8 s, 16.6 % of the 180 s limit | D-024 |

## 7. Retrieval (built)

Code: `app/src/municipal_assistant/retrieval/search.py`, shared by the evaluation and the future agent.

- **Configuration** (D-016, the defaults in `config.py`, pinned by a test):
  - bge-m3, hybrid dense plus BM25;
  - reciprocal rank fusion with k=60 and equal weights, fused in our code with deterministic tie-breaking (D-015);
  - 40 candidates per branch, top 10;
  - chunks of 350 tokens; no reranker.
- **Golden set:** `tests/eval/retrieval/v1/golden.json`, with 50 queries labelled as (document, page, terms), so the labels survive any change of chunking (D-014).
- **Results:** recall@10 96.9 %, complete@10 95.3 %, MRR 0.841; the canary queries pass; p95 latency 93 ms in development.
- **Rejected after measuring:** larger Qwen3 embedding models (no gain query by query), the bge-reranker-v2-m3 reranker (no gain at k≥5, seconds of CPU per query), chunks of 200 or 500 tokens.
- **Regression gate:** `python -m municipal_assistant.evaluation.retrieval_eval --check --min-recall 0.95`. It also runs in a one-off container on release day.

## 8. Chat agent (Step 6, built)

**Built** (plan `docs/plan-step-6.md`):
- **6a, the case client** (section 9.1, D-025).
- **6b, proposals and the confirm flow** (`agent/proposals.py`, `agent/confirm.py`, D-026):
  - **A proposal** is validated (trimmed, within the Delivery Pack lengths, no control characters), shown word for word (`proposal_text`), and stored server-side, one per chat. It expires after 30 minutes, and the store is bounded.
  - **Only a message that is exactly `confirm`,** after trimming surrounding whitespace, executes **that** proposal, once. `Confirm`, `confirm.` or `yes, confirm` are other messages, and other messages discard the proposal.
  - **Execution:** snapshot the records the write will change, write once, and on an unknown outcome read back and report what is stored (a new reference with the same title and report, or a new `follow_up_id` with the same text).
  - **If the service is unavailable before anything is sent,** the proposal stays pending for a person to confirm again. After an unknown outcome it is dropped, so a second `confirm` cannot write twice.
  - Every reply that reports a save contains the record id. Concurrent `confirm`s on one chat write once.
- **6c, `search_policies` and citations** (`agent/policy_search.py`, `agent/citations.py`, D-027):
  - The retrieval of Step 3 (bge-m3 hybrid, k=10). Its passages are labelled `S1`, `S2`, … for the turn and wrapped as untrusted data, with angle brackets and quotes escaped so that document text cannot close the wrapper.
  - The model answers with strict JSON `{status, reply, cited_ids}`; the status is `answered`, `partial` or `cannot_verify`.
  - **Code builds the citations,** with these rules:
    - only labels retrieved in this turn count, each becoming its document and first page (an integer);
    - `cannot_verify` carries no citation and always says "I cannot verify";
    - `answered` whose text says it cannot verify becomes `partial`;
    - an answer with no valid citation, in a turn that read no case record, becomes `cannot_verify` with a standard reply, because its text could come from memory.
  - **Empty index, no results, unavailable:** three outcomes kept apart. An empty index (no collection yet) is not an error; an index or embedding outage is "unavailable". All three lead to "cannot verify".
- **6d, the tool loop** (`agent/model.py`, `agent/prompt.py`, `agent/tools.py`, `agent/loop.py`, D-028):
  - **The model interface** is one Chat Completions call (`ChatModel`). The real adapter comes in 6f.
  - **Instructions:** a static system prompt and a static final-answer instruction (`agent-v1`; `agent-v3` since D-033, with two fixed endings of the final instruction, for turns with and without passages). Case records and passages arrive only as wrapped, escaped tool results.
  - **Two phases per turn:**
    - tools: up to 6 model calls, tool arguments validated strictly (no extra fields, no coercion, lengths);
    - answer: one call without tools and with the strict JSON schema. With `CHAT_PHASE2_HISTORY=false` it sees the system prompt and the current turn only (message, tool calls and results, the draft), not the earlier turns (D-049; the default is `true`).

    A proposal ends the turn with its exact text, written by code.
  - **Tools by role,** from the session: a resident gets only `search_policies`; staff and the unauthenticated contract caller get all five. A tool outside the role is refused, not executed.
  - **Stops,** each with a fixed reply that says nothing was saved:
    - `finish_reason == "length"`;
    - the 100 s deadline of the turn (each call gets at most the time left);
    - the iteration cap;
    - a tool call written as text;
    - a proposal or a save written as text, after one nudge (D-033);
    - an invalid final answer;
    - a failing model endpoint.
  - **The case service:** when it was unavailable in the turn and the reply does not say so, code adds "unavailable; this does not mean the case is missing".
  - **No write path:** the agent has none. A write happens only in the confirm flow (6b).
- **6e, `POST /chat`** (`api/chat.py`, `agent/chat_state.py`, `agent/openai_model.py`, D-029):
  - **The contract:** `{message}` in, `{reply, citations}` out, plus the UI fields `proposal`, `write_result` and `case_reference`. The body is strict (only `message`, 1–4000 characters).
  - **The `chat_id` cookie** is HttpOnly and SameSite=Lax. Ids are made by the server only, so an unknown or expired id starts a new chat. The chat state is in memory: the history (texts only, the newest 12 messages), 2 hours of idle time, at most 5,000 chats. Turns answered by code (a proposal, a confirm, a cancel) stay out of the history, because the model copied their form (D-033).
  - **One turn, in order:** the confirm flow first; otherwise the agent, with "The previous proposal was discarded" added when a proposal was dropped. A new proposal is stored for the chat.
  - **The role comes from the session:** a resident gets the search only; an anonymous caller gets the staff tools.
  - **`POST /api/chat/reset`** forgets the chat and its proposal, and clears the cookie.
  - **Audit, never the text:** `chat`, with the agent's outcome; `chat_confirm`, with the confirm flow's outcome and the saved record's id (or `discarded`).
  - **First real run (29 Nov, D-030):** Qwen3.6-35B-A3B on Ollama, development PC.
    - The acceptance cases: **GO**, 8/8, with all three gates passed and a chat p50 of 1.3 s.
    - The smoke check SM-01 passes on an empty index.
    - The run found and fixed three faults: passage ids shown in replies, a policy sentence in the case-unavailable reply, and the missing section heading in passages.
  - **Step 7b (29 Nov, D-033):** the UI on the real backend, checked in a browser with the real model.
    - Three faults fixed: a password in a URL (forms without `method`), the model copying turns answered by code, and an incomplete AT-04 answer.
    - Prompt `agent-v3`, measured against three variants: AT-04 step 1 went from 3/10 to 18/20.
    - Acceptance GO 3/3; smoke check GO; browser check 17/17, three times.
  - **The context budget (D-031):** every model call fits the model's window by construction, using Lorenzo's zones (`agent/context_budget.py`, from the first terminal chat: D-037).
    - **Instructions:** fixed, about 1,350 tokens.
    - **Tool results:** `RETRIEVED_CONTEXT_BUDGET` per turn. A search keeps only the passages that fit and labels only those; case records are shortened.
    - **The message:** never cut; one that cannot fit is refused.
    - **History:** the oldest messages are dropped first.
    - **Estimates:** tokens are estimated at 3.0 characters per token (3.18 measured).
    - **The last check:** before every call; if the prompt would not fit, the turn stops as `stopped:context`, rather than letting the server cut the system prompt.
    - **Start-up:** impossible settings stop the app.
    - **The window itself:** `CONTEXT_WINDOW` must be the server's real window.
  - **The model:** `OpenAIChatModel`, through Chat Completions with the `openai` client. Transient failures are retried once and timeouts are not; the SDK's retries are off; `CHAT_EXTRA_BODY` switches reasoning off. With no `LLM_MODEL`, the chat answers that it is temporarily unavailable.

**Existing parts** (Lorenzo, merged into `develop` on 29 Nov; documented in `app/README.md`):
- a chat service with history and a token budget;
- Phoenix tracing, one trace per conversation;
- a terminal CLI;
- a chat evaluation harness.

**What Step 6 must add** (design rules from the course, L22, L24, L25):

- the `POST /chat` endpoint with the `chat_id` cookie;
- tools: `search_policies`, `list_cases`, `get_case`, `propose_case`, `propose_follow_up`. The last two only create proposals;
- the deterministic confirm flow and the read-back after a timed-out write (§2.3);
- citations only from retrieved chunk ids;
- abstention without evidence, keeping "missing", "unavailable" and "stopped" distinct;
- a static system prompt and tool descriptions, with retrieved chunks wrapped as data with their `document_id` and page. Since D-038 the prompts are versioned files in `prompts/`, chosen by `PROMPT_AGENT_*` and stored in Phoenix's Prompts by the evaluation;
- strict validation of tool arguments; authorisation from the server-side session, never from model arguments;
- retries only on reads and model calls, never on case-service writes;
- an overall deadline per request; `finish_reason == "length"` treated as "stopped";
- tools by role: residents get only `search_policies`.

**Chat model:** proposal D-022, `Qwen/Qwen3.6-35B-A3B`, a mixture of experts with about 3B active parameters, because decode speed on the Spark is bound by its 273 GB/s of memory bandwidth. To agree.

## 9. Case service and dummy (built)

Code: `dummy_cases/`, a separate workspace member with its own Dockerfile (D-019).

- It implements §2.2 exactly:
  - Bearer token compared in constant time;
  - lengths measured after trimming, and the trimmed text stored;
  - strict bodies (unknown fields give 422);
  - check order: token (401), outage (503), body (422), reference (404).
- **Seed:** five housing-repair cases covering every status, including an inspection with no repair and a case with a saved note. References change at every reset unless pinned, so hardcoded references fail in development.
- **Test controls** (behind the token):
  - `POST /_test/reset`;
  - `POST /_test/outage` with `unavailable` (503), `slow` (the write is stored, then the reply is late, to reproduce a timed-out write) or `none`.
- **Image:** arm64, 236 MB, non-root, with a health check.

### 9.1 The backend's client (Step 6a, D-025)

Code: `app/src/municipal_assistant/cases/` (`models.py`, `client.py`). Settings: `CASE_SERVICE_URL`, `CASE_SERVICE_TOKEN`, and `CASE_SERVICE_TIMEOUT_S` (10 s).

- **The token** is sent only in the `Authorization` header. Redirects are not followed, so the token cannot be carried to another host. The token is a `SecretStr` setting, so the log redaction of D-024 covers it.
- **Errors by kind**, so that the assistant says the right thing:

  | Kind | Raised for |
  | --- | --- |
  | `unavailable` | 503, timeouts, connection errors, and 5xx on reads |
  | `not_found` | 404 |
  | `rejected` | 422 |
  | `token_refused` | 401 and 403 |
  | `unexpected` | another status, or a body that breaks the contract |
  | `write_outcome_unknown` | see the write rules below |

- **Reads** are retried once, after 0.5 s, when the service is unavailable.
- **Writes** are never retried.
  - A write that fails before the request leaves (connection refused, no free connection) wrote nothing, so it is `unavailable`.
  - A write whose answer was lost is `write_outcome_unknown`, and the records must be read back before anything is reported (§2.3, rule 4). That covers a timeout while waiting, a dropped connection, a 5xx other than 503, and a 201 whose body cannot be read.
- **Records:** unknown fields of the hosted service are ignored, and a status outside the three documented ones is `unexpected`. `observations` is documented only as a list, so text and JSON items are both accepted.
- **References** are discovered through `GET /cases` and percent-encoded in the path, so a reference cannot change the URL. Empty, over-long or non-printable references are never sent.
- **Lengths** (title 1–120, report 1–2000, note 1–1000, after trimming) are checked before sending.
- **Not part of `/health`:** the case service is external, and its outage is a state that the chat reports (AT-07).
- **Case panel:** `GET /api/cases/{ref}`, for helpdesk and admin. Every lookup is audited as `case_view`. The answers:

  | Answer | When |
  | --- | --- |
  | 404 | unknown reference |
  | 503 | the service is unavailable or not configured, and the reply says "this does not mean the case is missing" |
  | 502 | the service refused the token, or gave an unexpected answer |
  | 422 | the reference is over-long |

## 10. Data stores

### 10.1 Qdrant

One collection per embedding model, `chunks__bge-m3`, with named vectors `dense` (1024 dimensions) and `bm25` (sparse, IDF modifier).

**Payload of each chunk:** document id, title, page, pages, section path, kind (text or table), extraction method, position, tokens, ingestion time and `status`. The document-level fields sit on the chunk at position 0, so the index is the source of the document list.

### 10.2 PostgreSQL

Schema: `infra/postgres/init.sql`. It is idempotent, and is applied by the postgres image on a fresh volume or by `python -m municipal_assistant.db.manage apply-schema`.

| Table | Columns | Rules |
| --- | --- | --- |
| `users` | id, username, password_hash, role, active, created_at | username `^[a-z0-9._-]{3,64}$`; argon2 hash; role `citizen`, `helpdesk` or `admin` (D-017) |
| `audit_log` | id, ts, request_id, actor, role, action, target, outcome, latency_ms, model_config | append-only through triggers; free text capped at 200 characters; no secrets or message text |
| `notice_acknowledgements` | id, user_id, notice_version, notice_sha256, acknowledged_at | unique per user and version; append-only (D-023) |

**Hardening still open:** the app connects as the database owner; a least-privilege role is planned.

## 11. Web UI and UI API (on the real backend since Step 7b)

Code: `frontend/src/`, with no build step and no dependencies. The UI-only endpoints are specified in [ui-api.md](ui-api.md).

- **Pages:**
  - `login.html`;
  - `notice.html`, the information notice, until it is acknowledged;
  - `app.html`, with role-based panels: chat, sources, case panel, policy upload, and administration for admins.
- **Roles** are always checked on the server. Hiding panels in the page is cosmetic.
- **Write proposals** appear in a card whose Confirm and Cancel buttons send the literal messages `confirm` and `cancel`, as the tests do. No request is ever retried automatically.
- **The notice gate:** `require_user`, the default dependency of every UI-only endpoint, answers 403 `notice_required` until the notice in force is acknowledged. The contract endpoints never ask for it, and a behavioural test covers every route.
- **In-browser mock** (`js/mock.js`): it implements the same contract and the write-safety rules. Since Step 7b the pages use the real backend; `?mock=1` switches a page to the mock, for UI work without a backend (D-033).
- **Every form posts** (`method="post"`): a submit made before the scripts load must never put a password in a URL. A unit test checks every form (D-033).
- **The frontend's files are served with `Cache-Control: no-cache`** (`RevalidatedStaticFiles` in `api/app.py`): the browser keeps its copy but revalidates it with the ETag before each use, and gets a short 304 when nothing changed. Without it, a browser reused an old `login.js` with a new `login.html` after an update (1 Dec).

## 12. Testing and evaluation

| Layer | Command | Size (2 Dec) |
| --- | --- | --- |
| Unit and integration tests (Python) | `uv run pytest` | 957 pass on `feat/quarantine-review` (Lorenzo's prompt tests pass on `develop` since `561d680`). The PostgreSQL tests run in a throw-away schema and are skipped without a server; tests that call a model are marked `live` and excluded by default |
| Frontend tests | `node --test frontend/tests/` | 82 passing |
| Browser check of the notice flow | `node frontend/tests/browser/notice-flow.browser.mjs` | 24/24 on the mock; 21/21 on the real backend (the admin's first sign-in, 1 Dec). The 390 px check covers the sign-in, notice and assistant pages, and compares with `clientWidth`: the earlier check could never fail (frontend/README.md) |
| Browser check of the chat (real backend and model) | `node frontend/tests/browser/chat-flow.browser.mjs` | 17/17, three runs on Ollama (D-033); 17/17 again on 1 Dec. On local vLLM with Qwen3.5-9B: 6/7, the second turn repeated the first answer (D-045); with `CHAT_PHASE2_HISTORY=false`, 17/17 three times (D-049) |
| Browser check of withheld content and the password button (real backend) | `node frontend/tests/browser/quarantine-flow.browser.mjs` | 29/29, twice (D-043). Each run leaves one small document in the index, its passage rejected |
| Browser check of the admin views (real backend) | `node frontend/tests/browser/admin-flow.browser.mjs` | 23/23, two runs (1 Dec): the users table, a user created, a duplicate and a short password refused, the audit rows, the documents panel and a PDF, and the admin API closed to the help desk. Each run leaves a user `e2e-<timestamp>` in the development database: there is no endpoint to delete one |
| Extraction evaluation | `python -m municipal_assistant.ingestion.evaluate_extraction ...` | `extraction-eval.md` |
| Retrieval evaluation and gate | `python -m municipal_assistant.evaluation.retrieval_eval [--check]` | `retrieval-eval.md` |
| Acceptance runner | `python -m municipal_assistant.acceptance --app-url ...` | 8 cases plus the smoke check; GO 3/3 and SM-01 GO with `agent-v3` on the development PC (D-033); GO 8/8 on 1 Dec with the prompts selected by default since D-038, `agent_system` v5 and the final instructions v4 (D-040); on local vLLM (Qwen3.5-9B FP8): GO 8/8 twice, and again through the release installer in a runner container (D-045, D-047). On 3 Dec, the final code on Ollama: GO 8/8 with the phase-2 history; with `CHAT_PHASE2_HISTORY=false`, one NO-GO (AT-04's known citation miss) and one GO 8/8; on vLLM 9B with `false`, GO 8/8 (D-049) |
| Release installer | `python3 scripts/release.py` | 21 unit tests, including its revisions and flags checked against the runbook; rehearsed end to end on 2 Dec (D-047) |
| Static checks | `ruff check`, `ruff format --check`, `ty check` | clean |

**The acceptance runner** is a black-box HTTP client:
- it takes snapshots of the case service before and after every message, so it sees any unexpected write;
- it applies the rubric and judges the three gates separately; a gate nobody could exercise is "not evaluated", never a pass.

**Release criteria** are written before the chat is evaluated: [release-criteria.md](release-criteria.md) v1, with hard criteria H1–H10 and soft criteria S1–S5.

## 13. Deployment and operations

- **Images:**
  - `app/Dockerfile`: backend and frontend, with the OCR models baked in and verified by SHA-256; non-root, with a health check; about 325 MB for arm64;
  - `dummy_cases/Dockerfile`.
  - Both are built with `docker buildx build --platform linux/arm64`.
- **Compose:** Qdrant, PostgreSQL, the app and the dummy. Variables are listed one by one, so the container never receives the seed passwords (D-021).
- **Models:** vLLM runs outside compose, attached to its network, with an explicit `--gpu-memory-utilization` on the shared machine.
  - Chat: `Qwen/Qwen3.6-35B-A3B-FP8` with `--language-model-only`; fallbacks `Qwen/Qwen3.5-9B`, then Gemma 4 26B-A4B.
  - Embeddings: `BAAI/bge-m3`.
  - Every model runs at a pinned revision (D-022, D-045, D-046). The organisers download the weights: `docs/organisers-models-request.md`.
- **Release installer** (D-047): `python3 scripts/release.py` runs the runbook's steps behind a terminal menu, with the standard library only. Smoke and acceptance run in a one-off app container, so the Spark needs no uv.
- **Logs** (D-040): each app line reads `<UTC time> <level> <request id> <logger>: <message>`. The request id is the response's `X-Request-ID` and the `request_id` of its audit rows, so one id finds every line of a request; outside a request it is `-`. The middleware adds one line per request (`municipal_assistant.api.requests`: method, path without the query string, status, duration, trace id), except successful `/health` probes. Uvicorn's own lines keep uvicorn's format. Every record is redacted when created (D-024). Which logs to save on release day, and when: [release-runbook.md](release-runbook.md), section 3b.
- **Release procedure:** [release-runbook.md](release-runbook.md). It covers:
  - the day-before checklist and the vLLM commands;
  - the `.env` table;
  - the start from an empty index, the smoke check, the acceptance run and the retrieval gate;
  - go/no-go and rollback.
- **Rehearsal (28 Nov, compose, empty volumes):** 12/12 PDFs in 67 s, 134 chunks, retrieval gate passed.
- **Rehearsal with the chat (1 Dec, D-041):** Lorenzo's model probe passed; smoke check SM-01 GO on the empty index; acceptance GO 8/8 (ingestion 54.6 s, chat p50 1.4 s); no secret in the logs or the results. A local compose run against Ollama needs an override for the 8192-token window, and building on the development PC needs a workaround for Avast's HTTPS scanning (D-041). Still to do: a run on the Spark itself.
- **Local vLLM test (2 Dec, D-045):** vLLM 0.34 in Docker on the development GPU, with Qwen3.5-4B and 9B (the family of Qwen3.6) and bge-m3.
  - Results: probe 7/7, SM-01 GO, acceptance GO 8/8 twice with the 9B, retrieval equal to Ollama's.
  - Runbook fixes: `--entrypoint` on every `docker run`, `--gpus all` for the version and parser checks, and `--language-model-only`.
- **Installer rehearsal (2 Dec, D-047):** project `latentia-rehearsal`, dummy case service, 9B. Run 1 stopped correctly on a KV-memory error; run 2 passed every step: SM-01 GO, acceptance GO 8/8.

## 14. Known limitations and open points

- **The release model has not run on vLLM yet:** so far Qwen3.6-35B is measured on Ollama (Q4), and the Qwen3.5 models on local vLLM (D-045). On the Spark, the smoke check, the acceptance runs and a reading of the replies decide.
- **The phase-2 call sometimes repeats the previous turn's answer** in a multi-turn chat (Qwen3.5-9B on vLLM, D-045). With `CHAT_PHASE2_HISTORY=false` it was not seen again (S1 40/40, browser chat check 17/17 three times), and nothing measured degraded (D-049). The default is still `true`, and `compose.yaml` does not forward the variable: the value for Friday is to agree with Lorenzo.
- **AT-04's first step can miss one of its two citations** whatever the settings (8–10 runs in 10 cite both, D-033, D-049): a release risk for the citation gate.
- **No UI accounts are created on the Spark** by the installer, and a live demo in the UI needs them (D-047, open).
- **A letter chat may answer from the letter alone** (D-048): such a reply is labelled "comes from the letter only", but code cannot tell a fact read in the letter from one the model knew. One letter per chat; a long letter is cut.
- **A released withheld passage** is a standalone chunk with its page, not merged back into its paragraph (D-043).
- **AT-04 is the fragile case:** on the development model about 1 run in 10 cites only one of its two pages (D-033).
- **The model does not see earlier proposals or saves** in the chat: a follow-up about one needs the case reference again (D-033).
- **Single instance:** chat state and login throttling are in memory.
- **The contract API is unauthenticated** (§2.1); in production it would need a gateway.
- **Citations of table chunks:** a table spanning pages 2–4 is cited as page 2, while the row used may be on page 3.
- **Minor chunking weaknesses** were measured and left as they are (D-016).
- **Upload time** is dominated by the OCR of the visibility check. The time limit (D-024) is cooperative, so one very slow page can overrun it by that page's time. At about 2 s per scanned page, a scanned PDF of more than about 90 pages is refused, although the page limit is 300.
- **Log redaction covers `logging` only** (D-024): text written with `print`, and spans exported by tracing, are not covered. Secrets shorter than 8 characters are matched only by their shape.
- **Uvicorn's access line carries no request id** (D-040); the app's own request line does.
- **Legal texts** are drafts (section 5.1).
- **Stored conversations:** the owner wants every conversation kept, to learn from it (D-017, open). The notice v1 and the user manual say that the chat context lives only in memory. If conversations are stored, a notice v2 is needed, with the purpose, the retention, admin-only access, and no tokens or citizen letters in the stored text.

## 15. Decision index

| Record | Subject |
| --- | --- |
| D-001 | uv workspace with one member per component |
| D-002 | Corpus source and evaluation data |
| D-003 | Development databases |
| D-004 | Local secrets |
| D-005 | Frontend built first, against an in-browser mock |
| D-006 | User guides as Markdown with a minimal renderer |
| D-007 | Safety policy: quarantine spans, reject only unusable files |
| D-008 | OCR for the safety checks: RapidOCR without the orientation classifier |
| D-009 | No invisible characters in source code; lint settings |
| D-010 | Structure extraction: rule-based, measured on the references |
| D-011 | OCR for scanned pages: RapidOCR plus table reconstruction |
| D-012 | Chunking, vectors and index layout |
| D-013 | API shape for documents |
| D-014 | Retrieval evaluation method: evidence-level golden set |
| D-015 | Hybrid retrieval with deterministic rank fusion |
| D-016 | Retrieval configuration: bge-m3 hybrid, top 10, no reranker |
| D-017 | PostgreSQL store: schema, passwords, audit log |
| D-018 | Web UI sign-in, roles, admin endpoints, audit events |
| D-019 | Dummy case service |
| D-020 | Acceptance runner |
| D-021 | App image, compose service and release runbook |
| D-022 | Chat model for the release (proposal) |
| D-023 | AI notice and acknowledgement in the web UI |
| D-024 | Time limit on processing one upload; redaction of secrets in every log record |
| D-025 | Backend client of the case service; the case panel endpoint |
| D-026 | Write proposals and the deterministic confirm flow, with read-back |
| D-027 | `search_policies`, answer statuses and citations built by code |
| D-028 | The tool loop: two phases, tools by role, strict arguments, stops |
| D-029 | `POST /chat`: the cookie, the chat state, the turn order, the audit, the model adapter |
| D-030 | First real run of `/chat` (Qwen3.6 on Ollama): acceptance GO, smoke check, three faults fixed |
| D-031 | The context budget of a chat turn: zones, estimates, the last check before each model call |
| D-032 | Lorenzo's combined answer format, measured (decision pending) |
| D-033 | Step 7b: the UI on the real backend; a password in a URL, imitated turns, prompt `agent-v3` |
| D-034 | One trace shape for every path, in one Phoenix project |
| D-035 | Evaluating the agent: outcome and process, as Phoenix experiments |
| D-036 | One uv workspace, run from the root only |
| D-037 | The first terminal chat is removed; the agent is the only chat |
| D-038 | The agent's prompts as versioned files, selected in `.env`, stored in Phoenix's Prompts |
| D-039 | A monitoring dashboard: Streamlit over Phoenix, live and offline |
| D-040 | Log lines carry a UTC timestamp and the request id |
| D-041 | Compose rehearsal with the chat; building on the development PC behind Avast |
| D-042 | A content rule quarantines its sentence, not a whole multi-line text run |
| D-043 | Withheld passages: quarantined text is kept for an administrator's review |
| D-044 | A quarantined sentence never crosses a paragraph |
| D-045 | Local vLLM test: the app works on vLLM; runbook fixes; `--language-model-only` |
| D-046 | Fallback models: Qwen3.5-9B replaces Ministral; Gemma's pin follows its repository |
| D-047 | A release installer: the runbook's steps behind a terminal menu |
| D-048 | "Explain my letter" and "Explain a letter": read in memory, attached to the chat, never stored |
| D-049 | Phase 2 without the earlier turns: a switch, measured; `false` recommended for the release |
| D-050 | The LLM guardrail at ingestion: the chat model rates each chunk; off by default |
| D-051 | Pre-release review: the document list with a withheld first chunk, outages as 503, masked logs, memory advice by error |

*Sections to complete as the work progresses: 3.3 and 8 (after Step 6), 12 (acceptance results), 13 (run on the Spark), plus a final section with the go/no-go record of 4 December.*
