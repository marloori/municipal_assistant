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
| **6d** | The tool loop with a fake model | Scripted tool calls; iteration cap; deadline; `length` gives "stopped"; text tool calls fail; arguments validated; tools by role |
| **6e** | `POST /chat`, the cookie, reset | Contract shape; `HttpOnly` cookie; a cleared cookie starts a new chat; `confirm` and `cancel` as plain text; the UI fields of `docs/ui-api.md` |
| **7b** | UI on the real backend without the chat | Sign-in, notice and documents work with `DEFAULT_USE_MOCK = false` |
| 6f | The real model | Wire into `ChatService` after Lorenzo's answers; Qwen3.6 on Ollama; smoke check; acceptance run |

## Waiting for Lorenzo (does not block 6a–6e)

- Replacing his output contract (`person_name`, `amount`, `urgency`) with "status, reply, cited ids".
- Chat Completions instead of the Responses API for tool calls.
- The async `ChatService` is reached from the sync app only in the endpoint (D-017 note, 28 Nov).

## Decisions taken here

- **The case service is not part of `/health`.** It is external, and its outage is a state the chat handles ("unavailable is not missing", AT-07). The app must stay up and say so.
- **Reads are retried once,** after 0.5 s, on timeouts, connection errors and 5xx. **Writes are never retried.**
  - A connection that fails before the request is sent means nothing was written: "unavailable".
  - A timeout after sending, a dropped connection, a 5xx other than 503, or a 201 whose body cannot be read means "outcome unknown": read back before saying anything (§2.3, rule 4).
- **Case references** are discovered through `GET /cases`, never hardcoded. They are percent-encoded in the URL path, so a reference cannot change the path.
