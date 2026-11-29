# Plan: Step 6, the chat agent and `POST /chat`

**Status:** in progress, 29 Nov 2026. Branch `feat/step-6-chat`, built on `feat/ai-notice-and-hardening`, which is in review as a PR into `develop`.

**Owner:** the frontend and databases owner. Lorenzo asked on 29 Nov that the FastAPI–chat integration be done on this side. His `ChatService` (`chat/`) and LLM client (`llm/`) are reused, not changed.

**Requirements:** technical documentation §2.1 (`/chat` contract), §2.2 (case service), §2.3 (write safety), §5 (security); `docs/ui-api.md` (UI fields of `/chat`, `GET /api/cases/{ref}`); D-022 (model and proposals for the agent).

## Layout

New packages, so that Lorenzo's `chat/` and `llm/` stay untouched while he cleans up `develop`:

| Module | Content |
| --- | --- |
| `cases/models.py` | The case service's records: `CaseSummary`, `Case`, `FollowUp` |
| `cases/client.py` | `CaseClient`: Bearer token from settings, timeouts, one retry on reads, never on writes; errors by kind (unavailable, not found, rejected, token refused, unexpected, write outcome unknown) |
| `api/cases.py` | `GET /api/cases/{ref}` for the case panel (helpdesk, admin) |
| `agent/proposals.py` | The pending write of a chat, stored server-side; `confirm` / `cancel` / anything else |
| `agent/confirm.py` | Deterministic execution of the stored proposal, and the read-back after a write whose outcome is unknown |
| `agent/citations.py` | Passage labels, answer statuses `answered` / `partial` / `cannot_verify`, citations built only from retrieved chunks |
| `agent/tools.py` | Tool schemas, strict argument validation, executors; tools per role (`citizen`: `search_policies` only) |
| `agent/loop.py` | The tool loop behind a small `ChatModel` protocol (Chat Completions): capped iterations, a deadline per request, `finish_reason == "length"` is "stopped", a tool call written as text is a failed turn |
| `api/chat.py` | `POST /chat` (contract) with the `chat_id` cookie, `POST /api/chat/reset` |

## Sub-steps, each with a checkpoint

| | Goal | Done when |
| --- | --- | --- |
| **6a** ✅ (D-025) | Case client and `GET /api/cases/{ref}` | Error mapping tested (200, 401, 404, 422, 503, timeouts, connection errors); reads retried once, writes never; a write that timed out after sending raises "outcome unknown"; contract tests against the real dummy app; the token appears only in the `Authorization` header |
| **6b** ✅ (D-026) | Proposals and the confirm flow | Unit tests: `confirm` executes the exact stored proposal once; `cancel` and any other message discard it; `confirm` with nothing pending; read-back after an unknown outcome (found and not found, for cases and notes); a second `confirm` finds nothing |
| **6c** ✅ (D-027) | `search_policies` and citations | Citations only from retrieved chunks, `page` an integer; `cannot_verify` empties the citations; an empty index gives "cannot verify" |
| **6d** ✅ (D-028) | The tool loop with a fake model | Scripted tool calls; iteration cap; deadline; `length` gives "stopped"; text tool calls fail; arguments validated; tools by role |
| **6e** ✅ (D-029) | `POST /chat`, the cookie, reset | Contract shape; `HttpOnly` cookie; a cleared cookie starts a new chat; `confirm` and `cancel` as plain text; the UI fields of `docs/ui-api.md` |
| **7b** ✅ (D-033) | UI on the real backend, chat included | `DEFAULT_USE_MOCK = false`; the browser check of the chat passes 17/17 with the real model; acceptance and smoke check GO after the fixes |
| 6f (part 1 ✅, D-030) | The real model | Wire into `ChatService` after Lorenzo's answers; Qwen3.6 on Ollama; smoke check; acceptance run |

## Lorenzo's answers (29 Nov, evening)

- **Hands off:** he leaves `chat/`, `llm/`, `config.py` and `api/app.py` alone until the Step 6 code is merged.
- **Chat Completions** instead of the Responses API for tool calls: agreed.
- **The async `ChatService`,** reached from the sync app only in the endpoint: agreed.
- **The answer format, to decide at the start of 6e.** He asks to keep his output fields next to ours: `person_name`, `reference_number`, `amount`, `date`, `urgency_level`, together with `status`, `reply` and `cited_ids`. Points to weigh first:
  - the `/chat` contract needs only `reply` and `citations`, so the extra fields would be internal (UI, audit);
  - a larger strict schema gives a model more ways to break it. Measure it on the three models with the D-022 probe before adopting it;
  - `person_name` is personal data. GDPR minimisation applies, and the AI notice v1 describes what is processed. Keep it only if the UI or the audit uses it, and never in logs or traces;
  - proposal: nullable fields of the phase-2 schema, not used by the contract, adopted after the measurement.
- **vLLM and the Spark:** Lorenzo prepares the `vllm serve` commands for the three models of D-022 and the checklist for the first minutes on the Spark.

## Decisions taken here

- **The case service is not part of `/health`.** It is external, and its outage is a state the chat handles ("unavailable is not missing", AT-07). The app must stay up and say so.
- **Reads are retried once,** after 0.5 s, on timeouts, connection errors and 5xx. **Writes are never retried.**
  - A connection that fails before the request is sent means nothing was written: "unavailable".
  - A timeout after sending, a dropped connection, a 5xx other than 503, or a 201 whose body cannot be read means "outcome unknown": read back before saying anything (§2.3, rule 4).
- **Case references** are discovered through `GET /cases`, never hardcoded. They are percent-encoded in the URL path, so a reference cannot change the path.

## Done: 6e (`POST /chat`); the notes below were the plan for it

**6f, part 1, done (D-030):** `/chat` with Qwen3.6 on Ollama; acceptance GO 8/8; smoke check SM-01 passes. **Resume at 6f, part 2:**
- ~~the smoke suite's write gate should be "not applicable"~~: done;
- ~~the app's own INFO logs are invisible under uvicorn~~: done (`ensure_app_log_handler`);
- ~~**the context window**~~: done (D-031), on Lorenzo's `ContextBudget`. On this PC, `CONTEXT_WINDOW` must still be aligned with Ollama's 8,192 (owner's choice: `.env`, or raise Ollama's window);
- ~~the answer format~~: **measured (D-032).** The combined schema does not degrade the answers on the three models; it costs about 80 more output tokens and up to 0.9 s. To decide with Lorenzo: adopt it only together with a consumer of the fields;
- then his `ChatService`. Decide the answer format with Lorenzo (his extraction fields). Plug in his `ChatService` (history, budget, tracing) where it helps. ~~Then 7b, the UI on the real backend~~: done (D-033).

### The plan for 6e

Built and committed: 6a–6d (`cases/`, `agent/`). What 6e must wire, with what is already decided:

1. **Chat state, in memory, keyed by the `chat_id` cookie:**
   - the history (user and assistant texts only), capped;
   - the `ProposalStore` (D-026).

   The cookie is HttpOnly and SameSite=Lax. A missing or unknown cookie starts a new chat, and so does a cleared one. Bound the number of chats, as the proposal store does.
2. **`POST /chat` (contract),** `{message}` → `{reply, citations}`, plus the UI fields of `docs/ui-api.md` (`proposal`, `write_result`, `case_reference`). In order:
   - `ConfirmFlow.handle` first. `Handled` answers directly. On `PassThrough`, call `Agent.run`, and if a proposal was discarded, prefix the reply with `confirm.DISCARDED`;
   - an agent proposal goes into the store.
3. **The role comes from the session** (`optional_user`). Anonymous callers get the staff tools (D-026), which is the documented contract gap.
4. **`POST /api/chat/reset`:** clear the cookie and the chat's state and proposal. Sign-in and sign-out already delete the cookie.
5. **Audit:**
   - every confirmed save as `chat_write`, with its outcome and the record id as target;
   - every turn as `chat`, with its outcome. Never the message text.
6. **`Services`:**
   - a `Retriever` (`RetrievalConfig.from_settings`) and `PolicySearch(retriever, index.exists)`;
   - a `Toolbox`, an `Agent`, a `ConfirmFlow`;
   - the model. Until 6f, there is no real adapter, so the app needs either a minimal Chat Completions adapter (sync `openai` client; reasoning off as `reasoning_effort: "none"` on Ollama, `chat_template_kwargs: {"enable_thinking": false}` on vLLM; to verify) or a model that answers "temporarily unavailable". Decide at the start of 6e.
7. **The async `ChatService` of Lorenzo** is not needed for 6e. Integrate in 6f, after his answers.
8. **Tests:**
   - the contract shape, the cookie, a new chat, `confirm` and `cancel` as plain text;
   - a discarded proposal;
   - resident against staff tools;
   - the audit;
   - the acceptance runner end to end against the app, with a scripted fake model and the dummy (in-process).
