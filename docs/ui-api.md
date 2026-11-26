# UI API: backend endpoints used by the web interface

The Delivery Pack fixes three endpoints: `GET /health`, `POST /documents` and `POST /chat` ([CLAUDE.md](../CLAUDE.md) §2.1). The web interface needs a few more.

This document is the contract between [frontend/src/js/api.js](../frontend/src/js/api.js) and the FastAPI backend. Until the backend exists, the in-browser mock in [frontend/src/js/mock.js](../frontend/src/js/mock.js) implements it.

## Conventions

- **Same origin.** The backend serves the frontend files, so there is no CORS.
- **Data format.** JSON in and out. Uploads are the exception: multipart, with the field `file`.
- **Errors.** An HTTP status plus `{"detail": "<message safe to show to the user>"}`, which is the FastAPI default.
- **Roles.** The roles are `citizen`, `helpdesk` and `admin`. The backend checks the role on every request; hiding panels in the page is cosmetic only.
- **CSRF.** The session cookie is `SameSite=Strict`, and state-changing endpoints accept only JSON or multipart bodies.
- **Secrets.** Nothing secret reaches the browser. The case-service token stays in the backend.
- **Request id.** Every response carries `X-Request-ID`. The same id is written into the audit records of that request.
- **Sessions.** The cookie holds only the username and an expiry, signed. The role and the active flag are read from the database on every request, so a deactivation takes effect at once. A database outage gives 503, never a misleading 401.
- **Readiness.** `GET /health` returns 200 only when the vector index, the embedding model (one word embedded) and PostgreSQL all answer; otherwise 503 with `problems`.

**Cookies.** The backend sets two cookies, both HttpOnly:

| Cookie | Purpose | Attributes |
| --- | --- | --- |
| `session` | Signed login session (username, role) | HttpOnly, `SameSite=Strict`, `Secure` over HTTPS |
| `chat_id` | Chat context required by the contract | HttpOnly, `SameSite=Lax` |

## Endpoints

| Method and path | Roles | Request | Response |
| --- | --- | --- | --- |
| `POST /api/auth/login` | anyone | `{username, password}` | 200 `{username, role}`, sets the `session` cookie and deletes `chat_id` (a new sign-in starts a new chat). 401 with the same message for an unknown user, a wrong password or a deactivated user. 429 with `Retry-After` after 5 failures for one username in 15 minutes. 503 when the user store is unavailable. |
| `POST /api/auth/logout` | anyone (idempotent) | — | 204. Clears the `session` and `chat_id` cookies. |
| `GET /api/auth/me` | signed in | — | 200 `{username, role}`, or 401. |
| `POST /chat` *(contract)* | anyone | `{message}` | See "The `/chat` response" below. |
| `POST /api/chat/reset` | anyone | — | 204. Clears the `chat_id` cookie and the server-side chat state; the page cannot clear an HttpOnly cookie itself. |
| `POST /documents` *(contract)* | anyone | multipart `file` | 201 `{document_id, status: "ready"}` |
| `GET /api/documents` | signed in | — | 200 `[{document_id, title, pages, ingested_at, uploaded_by}]` |
| `GET /api/documents/{document_id}/pdf` | helpdesk, admin | — | 200 `application/pdf`. The page opens it at `#page=N`. |
| `GET /api/cases/{case_reference}` | helpdesk, admin | — | 200: the full case, in the case-service shape. 404 unknown case. 503 case service unavailable. 502 when the case service rejects the backend's token; the page never sees the token. |
| `POST /api/letters/explain` *(P1)* | citizen | multipart `file` | 200 `{reply, citations}`. The file is processed in memory and never stored. |
| `GET /api/admin/users` | admin | — | 200 `[{username, role, active, created_at}]`. Never returns password hashes. |
| `POST /api/admin/users` | admin | `{username, password, role}` | 201: the created user. 409 if it already exists. 422 if invalid: the username must be 3–64 characters from `[A-Za-z0-9._-]`, the password at least 8 characters. |
| `GET /api/admin/audit?limit=100` | admin | — | 200 `[{ts, actor, role, action, target, outcome, latency_ms}]`, newest first |

The contract endpoints (`/chat`, `/documents`) stay unauthenticated, as the Delivery Pack requires. When a `session` cookie is present, the backend records that user in the audit log; otherwise the actor is `api`.

## The `/chat` response: contract fields plus optional UI fields

```json
{
  "reply": "I can save this note on case HOU-1042. Check it, then confirm or cancel.",
  "citations": [{ "document_id": "housing-repairs", "page": 1 }],
  "proposal": { "kind": "follow_up", "case_reference": "HOU-1042", "note": "..." },
  "write_result": null,
  "case_reference": "HOU-1042"
}
```

| Field | Meaning |
| --- | --- |
| `reply`, `citations` | Contract fields. The acceptance tests read only these two. |
| `proposal` | The write waiting for `confirm` or `cancel`, or `null`. It is either `{kind: "follow_up", case_reference, note}` or `{kind: "case", title, report}`. The backend stores the same proposal server-side; the page only displays it. |
| `write_result` | Set only on the turn that executed a confirmed write: `{kind, id, case_reference}`. `id` is the `follow_up_id` for a note and the `case_reference` for a new case. The `reply` must also contain the ID, because the tests read only `reply`. |
| `case_reference` | The case consulted in this turn, or `null`. The page loads it into the case panel through `GET /api/cases/{case_reference}`. |

## Behaviour the page relies on

- **Confirm and Cancel.** The buttons send the literal messages `confirm` and `cancel` through `/chat`, exactly as the tests do.
- **No retries.** The page never retries a request automatically. A timed-out `confirm` is reported as "may or may not have been saved", and the user is told to check the case panel.
- **New chat.** The button calls `/api/chat/reset` and clears the screen, so the next resident never sees the previous resident's case.
- **Timeouts.** Chat 120 s, upload 300 s (`POST /documents` is synchronous), every other call 15 s. They are set in [frontend/src/js/config.js](../frontend/src/js/config.js).
