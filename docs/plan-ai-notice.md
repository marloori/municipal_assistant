# Plan: AI notice and acknowledgement in the web UI (handoff, 29 Nov 2026)

**Status:** **done on 29 Nov 2026**, on branch `ai-notice` (from `step-9-docker`, because `develop` does not contain our work yet). What was built and why is in **D-023** (`docs/decisions.md`); this file stays as the plan.

Changes from the plan, decided with the owner on 29 Nov:
- **Decision 7:** no "Decline" button for now; everyone gets only "I have read it". The residents' Decline moves to P1 with the citizen features.
- **Version format:** an integer label, `v1` (not `2026-11-29.1`).
- **Retention:** example periods in the draft, marked "proposal".
- **Texts:** two Markdown files per version (`frontend/src/legal/ai-notice-v1.md` and `-full.md`) instead of `ai-notice-v1.html`, rendered as text-only DOM; the SHA-256 covers both.
- **Gate:** `require_user` itself now requires the acknowledgement, and `require_signed_in` is the exempt variant, so a new UI endpoint is gated by default (instead of a separate `require_notice` dependency).
- **Audit action:** `notice_acknowledge`, following the existing naming, instead of `notice.acknowledged`.
- `GET /api/notice` returns `summary_url` and `full_url` instead of one `url`.

Written at the end of a long session so that a fresh session can pick it up.

**Owner:** frontend and databases owner. **Lorenzo's code:** not touched, apart from one router line in `api/app.py` (section 7).

## 1. Goal and "done when"

**Goal.** Before using the web UI for the first time, every user reads a short notice: they are using a service that answers with a language model, and their data are processed under the GDPR. They tick a box to acknowledge it. A link opens a modal with a short extract of the legal references; a lawyer will write the final text later. The acknowledgement is stored in PostgreSQL, per user and per notice version.

**Done when:**
- a user who has not acknowledged the current version cannot reach `app.html`. The server returns `notice_required` on the UI-only `/api/*` endpoints, and the UI shows the notice screen;
- the checkbox starts unticked, and the "Continue" button stays disabled until it is ticked;
- the acknowledgement is saved once per user and version, with an audit-log event;
- a new notice version asks again;
- the chat shows a permanent line saying that answers come from an AI system and the cited pages must be checked, and every assistant message is labelled as AI-generated;
- the contract endpoints (`/health`, `POST /documents`, `POST /chat`) behave exactly as before, and a test proves it;
- the mock, `docs/ui-api.md`, D-023 in `docs/decisions.md` and the user guides are updated; all tests and lint pass.

## 2. Design decisions (proposed; confirm at the start of the session)

1. **An acknowledgement, not a consent.** A municipality processes personal data because it performs a task in the public interest (GDPR Art. 6(1)(e)), not on the basis of consent. Recital 43 says consent is not a valid basis where there is a clear imbalance between the person and a public authority. The checkbox therefore says *"I have read and understood the information notice"*, never *"I consent"*. Labelling it as consent would be legally weaker, and it would wrongly suggest that the service works without it.
2. **At first login, not at registration.** The app has no self-registration: admins create users (`POST /api/admin/users`, `seed-dev`). The notice is shown at the first login, and again whenever its version changes.
3. **Two layers.**
   - The screen shows a short notice in plain language. GDPR Art. 12 requires a "concise, transparent, intelligible and easily accessible form, using clear and plain language", and AI Act Art. 50(5) asks for "clear and distinguishable" information at the first interaction at the latest. Bureaucratic wording would work against both.
   - The formal references go in the modal, which is the part the lawyer will rewrite.
4. **The disclosure stays visible during use,** not only at login (AI Act Art. 50(1)): a fixed line above the chat input, plus an "AI-generated, check the cited pages" label on every assistant message. That also counters automation bias (RAI 1, RAI 3).
5. **Versioned notice.** The UI-only endpoints return a `NOTICE_VERSION` constant (for example `2026-11-29.1`) together with the SHA-256 of the notice file. The stored row keeps both, so we can prove which text the user saw.
6. **Storage in PostgreSQL, cookies unchanged.** No new cookie and no localStorage for this. The two existing cookies are strictly necessary, so they need information but no consent banner (ePrivacy Directive Art. 5(3)):
   - `session`: signed, HttpOnly, SameSite=Strict; keeps the user logged in;
   - `chat_id`: SameSite=Lax; holds the chat context.

   The notice lists both cookies. Check with `grep -rn localStorage frontend/src` whether the UI stores anything else.
7. **Staff and residents get different choices.**
   - **Residents** can decline. They are then logged out and shown the non-AI channels (desk, phone): a public service must not depend on accepting an AI tool.
   - **Staff** (helpdesk, admin) use the tool for their job. For them the notice is information, so they get only "I have read it", with no decline button.
8. **Contract endpoints untouched.** The tests call them without logging in (CLAUDE.md §2.1), so the gate applies only to UI-only `/api/*` endpoints. `/api/auth/*` and `/api/notice*` are exempt, so that a user can log in, read the notice and acknowledge it.
9. **Jurisdiction (decided with the user, 29 Nov).** Latentia is a fictional municipality with no stated location. Its policy documents were adapted from public council documents chosen by the course, and everything is written in English because English is the course language. We apply **EU law and Italian law**. The notice states this in one sentence, for example: *"Latentia is a fictional municipality; this notice assumes EU law and Italian national law."*

## 3. Data model (`infra/postgres/init.sql`, idempotent)

```sql
CREATE TABLE IF NOT EXISTS notice_acknowledgements (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id         BIGINT NOT NULL REFERENCES users(id),
    notice_version  TEXT   NOT NULL CHECK (length(notice_version) BETWEEN 1 AND 40),
    notice_sha256   TEXT   NOT NULL CHECK (notice_sha256 ~ '^[0-9a-f]{64}$'),
    acknowledged_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, notice_version)
);
```

- Append-only, with the same trigger pattern as `audit_log`: there is no update and no delete.
- Check the real column names of `users` before writing this.
- Store no IP address or user agent (data minimisation, GDPR Art. 5(1)(c)). The audit log already has the request id.
- New module `db/notices.py` with parameterized queries: `current_ack(user_id, version)` and `record_ack(user_id, version, sha256)`. The insert uses `ON CONFLICT DO NOTHING`, so it is idempotent.

## 4. API (UI-only; document it in `docs/ui-api.md`)

| Endpoint | Auth | Behaviour |
| --- | --- | --- |
| `GET /api/notice` | none | `{version, sha256, url}`, where `url` points to the static notice file |
| `POST /api/notice/acknowledge` | session | body `{version, sha256}` (strict, no extra fields). The values must match the current ones, otherwise 409 `notice_outdated`. 204 on success, also when repeated. Writes the audit event `notice.acknowledged` |
| `GET /api/auth/me`, `POST /api/auth/login` | as today | the response gains `notice: {version, acknowledged: bool}` |
| other UI-only `/api/*` | session | a `require_notice` dependency returns 403 `{"detail": "notice_required"}` until the user has acknowledged |

The Streamlit back-office (Step 9b, Lorenzo) logs in as an admin, so it must handle `notice_required`. Tell Lorenzo.

## 5. Frontend (vanilla JS, `textContent` only)

- `login.js`: after login, if `notice.acknowledged` is false, show the notice screen (a new `notice.html`, or a section of `login.html`) instead of redirecting to `app.html`. `app.js` checks `/api/auth/me` and sends the user back to it if needed.
- **Notice screen:**
  - the short notice;
  - an unticked checkbox, with "Continue" disabled until it is ticked;
  - "Read the legal references", which opens the modal;
  - for residents, "Decline", which logs out and shows the alternative channels.
- **Modal:**
  - a native `<dialog>` with `aria-labelledby`, focus moved into it, Esc and a close button, focus returned on close. Public-sector websites must be accessible (Directive (EU) 2016/2102; in Italy, Law 4/2004);
  - its content is a static file `frontend/src/legal/ai-notice-v1.html`, marked at the top: **"Draft for illustration — not legal advice; the final text will be written by the legal office."**
- **`app.html`:**
  - the fixed disclosure line above the chat input;
  - the label on each assistant message;
  - a footer link "Information notice" that reopens the modal at any time.
- **`mock.js`:** implement the new endpoints and the `notice` field, so the UI keeps working with the mock.
- **Manuals:** one paragraph in the helpdesk and resident guides (AI literacy for staff, AI Act Art. 4).

## 6. Draft content (placeholder for the lawyer)

**Short notice (screen):**

> This service uses an artificial-intelligence system (a large language model) to draft answers from the Council's published policies. Answers can be wrong: check the cited pages, and contact the Civic Services desk for any decision. Your data are processed by the Council of Latentia to provide this service, under the EU General Data Protection Regulation. Read the information notice and the legal references.

**Modal sections:**
1. Who processes the data: the Council of Latentia (fictional controller) and the Data Protection Officer (contact placeholder; a DPO is mandatory for public authorities, GDPR Art. 37).
2. What the AI does and does not do: it drafts answers with citations. It takes no decision about the person (GDPR Art. 22). It writes to a case only after a staff member types `confirm`.
3. What data, why, legal basis (Art. 6(1)(e)), recipients, retention, rights (Art. 15–21), and the right to complain to the supervisory authority (GDPR Art. 13).
4. Where the model runs: on Council hardware (vLLM on the DGX Spark). No data go to external AI providers in production. Development uses fictional data only, because OpenRouter would be a transfer outside the Council (GDPR Chapter V).
5. Cookies: the table from section 2.6.
6. Legal references (table below), with links to the official texts.

| Reference | Why it applies | Check |
| --- | --- | --- |
| AI Act, Reg. (EU) 2024/1689, [EUR-Lex](https://eur-lex.europa.eu/eli/reg/2024/1689/oj): Art. 50(1), 50(5) | inform people that they are interacting with an AI system, clearly and at the first interaction at the latest; applies from 2 Aug 2026 | verify against `context/AI_act.pdf`; also check whether the Digital Omnibus changed any dates |
| AI Act Art. 4 | AI literacy of the staff who use the system | verify |
| AI Act Art. 6 and Annex III point 5(a) | classification: a system used by public authorities to evaluate eligibility for public services would be high-risk. Our assistant informs and does not decide; the lawyer must confirm that it is not high-risk | **lawyer** |
| GDPR, Reg. (EU) 2016/679, [EUR-Lex](https://eur-lex.europa.eu/eli/reg/2016/679/oj): Art. 5, 6(1)(e), 12, 13, 15–21, 22, 25, 30, 35, 37; Recital 43 | lawful basis, transparency, rights, no automated decisions, privacy by design, record of processing, DPIA (new technology, public authority), DPO | verify |
| ePrivacy Directive 2002/58/EC Art. 5(3) | cookies: strictly necessary ones need information but no consent | verify |
| Italy: Legislative Decree 196/2003 as amended by Legislative Decree 101/2018; Garante cookie guidelines of 10 June 2021 | national privacy rules (Italian law applies by decision, section 2.9) | verify |
| Italy: Law 132/2025 on AI, Art. 14 (AI in public administration) | AI as support, the decision stays with the official, traceability | verify |
| Italy: Law 300/1970 Art. 4 | the audit log records staff actions; remote monitoring of workers has rules | **lawyer** |
| Accessibility: Directive (EU) 2016/2102; Italy Law 4/2004 | the notice and the modal must be accessible | verify |

**Retention (to define, and state in the notice):**
- chat context: in memory, lost at restart or logout;
- audit log: period to decide;
- acknowledgements: for as long as the account exists, plus a period to decide;
- uploaded policy PDFs: kept for provenance;
- citizen letters (P1): never stored.

## 7. Integration with Lorenzo's work

- Lorenzo is merging the three review branches. **Wait for that merge**, then branch `feat/ai-notice` from `develop`, as his rules require. If his merge is not ready, start `review/ai-notice` from `review/step-9-docker` and rebase it later: the files are almost all ours.
- **Files touched:**
  - ours: `infra/postgres/init.sql`, `db/notices.py` (new), `api/notice.py` (new), `api/auth.py`, `frontend/src/**`, `docs/ui-api.md`, `docs/decisions.md`, the manuals;
  - **shared:** one `include_router` line in `api/app.py`.
- **Not touched:** chat, `/chat`, compose, the acceptance runner. Two lines for Lorenzo: a new table and one router line; the back-office has to handle `notice_required`.

## 8. Tests

- **DB (integration, against the compose Postgres):** unique per (user, version); repeating is idempotent; update and delete are refused; a bad SHA-256 is rejected.
- **API:**
  - acknowledge works, with an audit row;
  - an old version or an old hash gets 409;
  - no session gets 401;
  - extra fields get 422;
  - a UI-only endpoint returns 403 `notice_required` before the acknowledgement and 200 after it;
  - **`/health`, `POST /documents` and `POST /chat` work without any acknowledgement.**
- **Frontend (`node --test`):**
  - the button stays disabled until the box is ticked;
  - decline logs out (residents only);
  - staff see no decline button;
  - the modal opens and closes, and focus returns;
  - the disclosure line and the message labels are present;
  - model text is rendered with `textContent`.

## 9. Order of work for the next session

1. Read this file and `CLAUDE.md`, then `docs/ui-api.md`, `api/auth.py`, `api/sessions.py`, `db/users.py`, `db/audit.py`, `infra/postgres/init.sql`, `frontend/src/js/login.js`, `app.js` and `mock.js`.
2. Confirm the decisions in section 2 and the open questions below with the user.
3. Verify the article numbers in section 6 against `context/AI_act.pdf`, and check that the GDPR and Italian references are current.
4. In order: DB, then API with tests, then mock and frontend with tests, then docs (D-023, `ui-api.md`, manuals, `status.md`, CLAUDE.md Step 7). Run lint and all tests, then stop for review.

**Open questions for the user** (jurisdiction is settled: EU and Italian law, section 2.9):
- The notice version format.
- Retention periods.
- Whether residents' "Decline" is wanted in this P1 phase (citizen login is P1).
