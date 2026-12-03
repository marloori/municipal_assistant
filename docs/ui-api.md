# UI API: backend endpoints used by the web interface

The Delivery Pack fixes three endpoints: `GET /health`, `POST /documents` and `POST /chat` ([technical documentation](technical-documentation.md) §2.1). The web interface needs a few more.

This document is the contract between [frontend/src/js/api.js](../frontend/src/js/api.js) and the FastAPI backend, which implements it. The in-browser mock in [frontend/src/js/mock.js](../frontend/src/js/mock.js) implements it too, for UI work without a backend (`?mock=1`, D-033).

## Conventions

- **Same origin.** The backend serves the frontend files, so there is no CORS.
- **Data format.** JSON in and out. Uploads are the exception: multipart, with the field `file`.
- **Errors.** An HTTP status plus `{"detail": "<message safe to show to the user>"}`, which is the FastAPI default. Two exceptions carry a code for the page to act on, not a sentence: `notice_required` and `notice_outdated` (below).
- **Roles.** The roles are `citizen`, `helpdesk` and `admin`. The backend checks the role on every request; hiding panels in the page is cosmetic only.
- **CSRF.** The session cookie is `SameSite=Strict`, and state-changing endpoints accept only JSON or multipart bodies.
- **Secrets.** Nothing secret reaches the browser. The case-service token stays in the backend.
- **Request id.** Every response carries `X-Request-ID`. The same id is written into the audit records of that request.
- **Sessions.** The cookie holds only the username and an expiry, signed. The role and the active flag are read from the database on every request, so a deactivation takes effect at once. A database outage gives 503, never a misleading 401.
- **Readiness.** `GET /health` returns 200 only when the vector index, the embedding model (one word embedded) and PostgreSQL all answer; otherwise 503 with `problems`.
- **Information notice (D-023).** Every user acknowledges the notice in force before using the UI. Until then, every UI-only endpoint marked "signed in" or with a role below answers **403 `{"detail": "notice_required"}`**, and the page shows `notice.html`. Exempt: `/api/auth/*`, `/api/notice` and `/api/notice/acknowledge`. The contract endpoints (`/health`, `/documents`, `/chat`) never ask for it. In the backend, `require_user` and `require_roles` enforce it; `require_signed_in` is the variant without the check, for the exempt endpoints only. A new UI endpoint is therefore gated by default, and a test fails if one is not.

**Cookies.** The backend sets two cookies, both HttpOnly:

| Cookie | Purpose | Attributes |
| --- | --- | --- |
| `session` | Signed login session (username, role) | HttpOnly, `SameSite=Strict`, `Secure` over HTTPS |
| `chat_id` | Chat context required by the contract | HttpOnly, `SameSite=Lax` |

## Endpoints

| Method and path | Roles | Request | Response |
| --- | --- | --- | --- |
| `POST /api/auth/login` | anyone | `{username, password}` | 200 `{username, role, notice: {version, acknowledged}}`, sets the `session` cookie and deletes `chat_id` (a new sign-in starts a new chat). 401 with the same message for an unknown user, a wrong password or a deactivated user. 429 with `Retry-After` after 5 failures for one username in 15 minutes. 503 when the user store is unavailable. |
| `POST /api/auth/logout` | anyone (idempotent) | — | 204. Clears the `session` and `chat_id` cookies. |
| `GET /api/auth/me` | signed in (no notice needed) | — | 200 `{username, role, notice: {version, acknowledged}}`, or 401. `notice` is `null` only when the app has no notice to show. |
| `GET /api/notice` | anyone | — | 200 `{version, sha256, summary_url, full_url}`: the notice in force. The URLs point to the two Markdown files under `legal/`. 503 when the app has no notice. |
| `POST /api/notice/acknowledge` | signed in (no notice needed) | `{version, sha256}`, no other field | 204, also when repeated (recorded once per user and version, audit action `notice_acknowledge`). 409 `notice_outdated` when the version or the hash is not the one in force: the page showed an old text and reloads it. 422 for an invalid body, 503 when the store is unavailable. |
| `POST /chat` *(contract)* | anyone | `{message}` | See "The `/chat` response" below. |
| `POST /api/chat/reset` | anyone | — | 204. Clears the `chat_id` cookie and the server-side chat state, including a pending proposal; the page cannot clear an HttpOnly cookie itself. Built in Step 6e (D-029). |
| `POST /documents` *(contract)* | anyone | multipart `file` | 201 `{document_id, status: "ready"}`, plus UI fields: `title`, `chunks`, `duplicate`, `seconds` and `withheld`, the number of passages kept out of the index for an administrator's review (D-043; for a duplicate, those still pending). When `withheld` > 0, the page warns the uploader that part of the document was refused and asks them to tell the administrator, and the audit log gets a `quarantine` record with outcome `pending`. |
| `GET /api/documents` | signed in | — | 200 `[{document_id, title, pages, ingested_at, uploaded_by}]` |
| `GET /api/documents/{document_id}/pdf` | helpdesk, admin | — | 200 `application/pdf`. The page opens it at `#page=N`. |
| `GET /api/cases/{case_reference}` | helpdesk, admin | — | 200: the full case, in the case-service shape. 404 unknown case. 503 case service unavailable or not configured; the message says that this does not mean the case is missing. 502 when the case service rejects the backend's token or answers outside the contract; the page never sees the token. 422 for a reference over 64 characters. Every lookup is audited (`case_view`). Built in Step 6a (D-025). |
| `POST /api/letters/explain` | citizen, helpdesk, admin | multipart `file` (PDF, at most 10 pages and 10 MB) | 200: the `/chat` response plus `letter: {pages, truncated, warning}`. The letter is read in memory with the upload's safety checks and OCR, attached to the chat (cookie) for follow-up questions on `/chat`, and never stored: not on disk, not in the index, not in PostgreSQL. Blocked content never reaches the model; `warning` is set for staff only, never for a resident, and every case is audited as `letter_flagged` (checks and counts, no text). A pending proposal is discarded. 413 too large, 422 not a usable PDF, no readable text or over 60 s, 503 no chat configured. Audited as `explain_letter` with the agent's outcome. Built for D-048. |
| `GET /api/admin/users` | admin | — | 200 `[{username, role, active, created_at}]`. Never returns password hashes. |
| `POST /api/admin/users` | admin | `{username, password, role}` | 201: the created user. 409 if it already exists. 422 if invalid: the username must be 3–64 characters from `[A-Za-z0-9._-]`, the password at least 8 characters. |
| `GET /api/admin/audit?limit=100` | admin | — | 200 `[{ts, actor, role, action, target, outcome, latency_ms}]`, newest first |
| `GET /api/admin/quarantine?state=pending` | admin | `state`: `pending` (default), `released`, `rejected` or `all` | 200 `[{passage_id, document_id, document_title, page, state, severity, checks, reasons, source, text, uploaded_by, ingested_at, reviewed_by, reviewed_at}]`, newest upload first. `text` is untrusted: invisible characters arrive as escapes (`\u200b`) and the page renders it as text only. `checks` and `reasons` pair up, most severe first; `source` is `text_layer` or `image`. 422 for another state, 503 when the index is unavailable. Built for D-043. |
| `POST /api/admin/quarantine/{passage_id}/release` | admin | — | 200: the passage, now `released`: searchable and citable with its document and page. 404 unknown id (or a normal chunk), 409 already released, 503 index unavailable. Audited as `quarantine_release`, target `<document_id> p.<page> <id prefix>: <before> -> <after>`. |
| `POST /api/admin/quarantine/{passage_id}/reject` | admin | — | 200: the passage, now `rejected`: never searched, kept as a record. Same errors; audited as `quarantine_reject`. A decision can be changed later, never back to pending; repeating the same decision is 409 and audited as `denied:unchanged`. |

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
