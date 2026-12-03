# Plan: the pre-release block (1–3 December 2026)

Written on Tue 1 Dec, evening, for the next session. Release: **Fri 4 Dec** (CLAUDE.md §1). The order was agreed with the owner: **3 → 7 → 6 → 4 → 1** this session, then **2** (the local vLLM test) first thing on Wed 2 Dec.

Each point below has its goal, its "done when", the files, the steps, the checks and the risks. At the start of each point, restate its goal and "done when" (CLAUDE.md §7). After each point, give a short checkpoint in Italian. **Stop for the owner's review after the five points, before any commit** (agreed on 1 Dec).

---

## 0. State at the end of 1 Dec

- **`develop` = `origin/develop` = `d1f55eb`.** It holds:
  - our Steps 6 and 7b (`feat/step-6-chat`, merged by fast-forward);
  - Lorenzo's PRs #7–#11:
    - the `vllm serve` commands, plus `infra/vllm/probe_models.py`;
    - tracing (D-034);
    - the agent evaluation (D-035);
    - one uv workspace, with his tests moved into `tests/` (D-036);
    - the terminal chat removed (D-037);
    - ty clean.
- **Verified on `develop` on 1 Dec:**
  - `uv sync`;
  - `uv run pytest`: 825 passed, with PostgreSQL up (12 skipped without it);
  - ruff check and ruff format clean on the **whole repo**: one convention since D-036, so `uv run ruff format .` is now allowed;
  - `uv run ty check` clean;
  - `node --test frontend/tests/`: 69/69;
  - **real stack:** acceptance GO 2/2 (`tests/acceptance/results/20261201-171056-acceptance`, `-171124-`), and the browser check of the chat 17/17;
  - no error and no secret in the app log.
- **Local leftovers:**
  - `feat/step-6-chat` and `feat/ai-notice-and-hardening` are merged, so they can be deleted. Ask first;
  - `frontend/src/images/latentia_logo.png` is untracked (point 6);
  - `CLAUDE.md` is untracked by agreement. Its backups are in `D:\fusionlab-backup\`.
- **Prompt in force:** `agent-v3` (D-033). Temperature 0.2. Do not change the prompt in this block without measuring (D-033 method, `output/model-probe/`).

## 0b. Session start checklist

1. Read `CLAUDE.md`, `docs/status.md` and this plan.
2. **Git:**
   - `git status -sb`, then `git fetch origin`;
   - if `origin/develop` moved: back up `CLAUDE.md` first (`cp CLAUDE.md /d/fusionlab-backup/CLAUDE-<date>.md`), then `git pull --ff-only`, then read Lorenzo's new journal and decisions.
3. **Branch:** `git switch -c feat/pre-release` from `develop`. The uncommitted plan and status files come along; they go into the first commit.
4. **Environment** (Windows; the Bash tool is Git Bash):
   - **Docker Desktop:** in PowerShell, `Start-Process "C:\Users\PC\AppData\Local\Programs\DockerDesktop\Docker Desktop.exe"`, then wait for `docker info`. The default path under `Program Files` does not exist.
   - **Databases:** `docker compose up -d qdrant postgres`. The development index `chunks__bge-m3` must hold 134 points (`curl -s http://127.0.0.1:6333/collections/chunks__bge-m3`).
   - **Ollama:** `Start-Process "C:\Users\PC\AppData\Local\Programs\Ollama\ollama app.exe"`. Then `curl -s http://127.0.0.1:11434/api/version` should print 0.40.18. Models: `qwen3.6:35b-a3b` (Q4_K_M, 16:06 on 29 Nov) and `bge-m3`. Ollama's context is **8192**.
   - **Dummy case service:** `uv run python -m dummy_cases`, in the background, with its log in the scratchpad.
   - **App:** `LLM_MODEL="qwen3.6:35b-a3b" uv run uvicorn --factory municipal_assistant.api.app:create_app --host 127.0.0.1 --port 8000`, in the background, with its log in the scratchpad. `.env` already has `CONTEXT_WINDOW=8192` and `RETRIEVED_CONTEXT_BUDGET=3500` (D-031). Tracing is off (`TRACE_ENABLED=false`).
   - **Passwords for the browser checks:** read them into the environment and **never print them**:
     - `export LATENTIA_UI_PASSWORD="$(grep -E '^SEED_HELPDESK_PASSWORD=' .env | cut -d= -f2- | sed -E "s/^[\"']//; s/[\"']$//")"`
     - for the admin: the same command with `SEED_ADMIN_PASSWORD`.
   - **uv downloads** need `--system-certs` (memory note).
5. **Checks after every point:**
   - `uv run pytest`, then `uv run ruff check . && uv run ruff format --check .`;
   - `uv run ty check`;
   - `node --test frontend/tests/`.
6. **Real-stack checks**, when a point touches the app or the frontend:
   - `uv run python -m municipal_assistant.acceptance --app-url http://127.0.0.1:8000 --model-config "qwen3.6:35b-a3b (Ollama Q4_K_M), prompt agent-v3, reasoning off, CONTEXT_WINDOW 8192"`
   - `node frontend/tests/browser/chat-flow.browser.mjs` (17 checks);
   - `node frontend/tests/browser/notice-flow.browser.mjs` (22 checks, on the mock).

### Pitfalls already met (do not repeat)

- **Escapes in tool-written files:** `\n` or `\u...` escapes inside content written by the Write or Edit tools can land as raw characters. In Python scripts, use `chr(10)` or triple-quoted strings. After writing, scan the changed files for hidden characters and CRLF (there is a scan snippet in the 29 Nov transcript: control characters, U+200B–U+200F, U+FEFF, U+2028/2029, U+00A0, `\r`).
- **Trailing spaces:** the Edit tool can drop a trailing space at the end of `old_string`/`new_string`. When the exact text matters (prompt texts!), diff the result.
- **Doc edits:** edits with `§` go through Python script files in the scratchpad (a `§` in a bash heredoc breaks the shell). Write with `write_bytes`, since `write_text` gives CRLF on Windows. Assert that each replacement matches exactly once.
- **Addresses:** `127.0.0.1`, never `localhost` (2 s per request on Windows).
- **uv:** run it from the root only; `uv run --project app` is gone (D-036).
- **Git:**
  - commit only when the owner asks;
  - end commit messages with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`;
  - never commit `.env` or `CLAUDE.md`;
  - never push to `main` or `develop`; no force-push.
- **`compose.yaml` is Lorenzo's:** do not edit it without agreement. Use an override file outside the repo for local runs (point 1).

---

## Point 3 — Runbook: keep the logs that explain a GO or a NO-GO (≈ 20 min)

**Goal:** on Friday, every log needed to explain the outcome is saved before it can be lost. Background: the 1 Dec discussion. App log lines are the only "why" of a failure; the audit log says only "what"; Phoenix is off. CLAUDE.md §1 says a no-go must be explained as clearly as a go.

**Done when:**
- `docs/release-runbook.md` has a "Logs to keep" subsection with what to save, the command, and when;
- the rollback (§8) and "after the slot" (§9) sections point to it, and say to save **before** any `down`, recreate, rebuild or restart;
- there is a token check that never prints the token.

**Facts:**
- The runbook has §1 (vLLM servers, started as `docker run -d` containers through a `VLLM_RUN` array, around line 164), §3 (start the app), §8 (rollback, around line 321), §9 (after the slot, around line 331) and line 333 (`docker compose logs app > app.log`).
- Read §1 first to get the vLLM container names, or add `--name` if there are none.

**Steps:**
1. Add the subsection, for example "3b. Logs to keep", referenced from §1, §3, §8 and §9. Its content:
   - **app:** `docker compose logs -t --no-color app > "$EVIDENCE/app-$(date -u +%H%M).log"`. `-t` adds Docker's timestamps; the app's own format has none until point 7;
   - **each vLLM server** (chat and embeddings): `docker logs -t <container> > "$EVIDENCE/vllm-<name>-<time>.log"`. An out-of-memory error, a tool-parser error or a context-length refusal is explained only there;
   - **acceptance results:** `tests/acceptance/results/<timestamp>-*`, as today;
   - **optional:** an audit-log export as CSV, for the slot's time window. It holds no message text: `docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\copy (select ts, request_id, actor, role, action, target, outcome, latency_ms from audit_log where ts > now() - interval '6 hours' order by ts) to stdout with csv header" > "$EVIDENCE/audit.csv"`.

   Put the backslash in `\copy` in the doc with a Python script, using `chr(92)` if needed.
2. **`EVIDENCE`:** a folder outside the repo or git-ignored. `output/release/<date>/` is git-ignored, since `output/` is; check `.gitignore`.
3. **Token check:** `grep -c -F "$CASE_SERVICE_TOKEN" "$EVIDENCE"/*.log` must print 0 for each file. It must not print the token: `grep -c` prints counts only.
4. **§8 rollback table:** add "save the logs first" to every row that restarts or removes containers.
5. **Retention note** (GDPR storage limitation): the logs hold technical data tied to people, such as case references in case-service paths. Keep them only for the evaluation, then delete them.

**Checks:** docs only. Re-read the section; no tests to run.

---

## Point 7 — Timestamp and request id on every app log line (≈ 1–1.5 h)

**Goal:** a log line can be matched with its HTTP request and its audit row. Today the format is `INFO:     module: message`, with no time and no request id (`log_redaction.ensure_app_log_handler`, formatter `"%(levelname)s:     %(name)s: %(message)s"`).

**Done when:**
- every record created while a request is handled carries that request's id: the same value as the `X-Request-ID` response header and the audit row's `request_id`;
- records outside a request carry `-`;
- the app's handler prints a UTC ISO 8601 timestamp with milliseconds, the level, the request id, the logger and the message;
- tests prove it for an async route, a **sync** route (FastAPI runs those in a worker thread), and two requests that must not mix ids;
- redaction still applies (the existing D-024 tests pass);
- the real server's log shows the new format;
- docs are updated.

**Facts:**
- The middleware is `request_context` in `app/src/municipal_assistant/api/app.py` (around line 165). It sets `request.state.request_id = uuid.uuid4().hex` and adds the `X-Request-ID` header.
- `log_redaction.py` wraps the logging **record factory** (`install_log_redaction`). `ensure_app_log_handler()` (around line 112) adds a `StreamHandler` to the `municipal_assistant` logger **only if the root logger has no handler**: under pytest it does nothing.
- Uvicorn's own access lines (`INFO: 127.0.0.1:... "POST /chat HTTP/1.1" 200 OK`) use uvicorn's logging config, not ours.
- The container runs uvicorn directly (`app/Dockerfile`, `CMD ["uvicorn", "--factory", ...]`). `serve.py` (Lorenzo's) wraps `uvicorn.run`.

**Design (recommended):**
1. New module `app/src/municipal_assistant/log_context.py`:
   - `REQUEST_ID: ContextVar[str] = ContextVar("request_id", default="-")`;
   - `current_request_id()`;
   - a context manager or a set/reset pair.
2. **Middleware:** `token = REQUEST_ID.set(request.state.request_id)`, then `try: response = await call_next(request) finally: REQUEST_ID.reset(token)`.
   - Verify by test that the value reaches a **sync** endpoint. Starlette runs it with `anyio.to_thread.run_sync`, which copies the context.
   - Verify that `BaseHTTPMiddleware`'s `call_next` task sees it.
3. **Put the id on every record through the record factory** that `log_redaction` already installs: one line, `record.request_id = current_request_id()`, plus a comment.
   - Why the factory: a logger-level filter applies only to records logged on that exact logger, not on its children, and handler filters are invisible to pytest's `caplog`.
   - Keep redaction and context separate in the code (a small helper), but in the same factory.
4. **Formatter** in `ensure_app_log_handler`: `"%(asctime)s %(levelname)s %(request_id)s %(name)s: %(message)s"`, with `converter = time.gmtime`, `datefmt="%Y-%m-%dT%H:%M:%S"`, and milliseconds plus `Z` via `default_msec_format = "%s.%03dZ"`.
5. **Optional, decide quickly:** one INFO line per request from the middleware (method, **path without the query string**, status, duration in ms). It gives a request line in our format with the id. Uvicorn's access log stays as it is: Docker's `-t` dates it, and it carries no id. Do not touch `serve.py` or the Dockerfile `CMD` for this.
6. **Tracing:** not needed now. If cheap, add the trace id to the request line when `TRACE_ENABLED` is on (`api/trace_context.py`).

**Tests:** a new `tests/unit/test_log_context.py`, plus extensions of the redaction tests:
- `caplog` records inside a request have `request_id == response.headers["X-Request-ID"]`, for an async route and a sync route (a test-only app with `create_app`'s middleware, or `create_app` with fakes, as in `tests/unit/api`);
- two sequential requests have different ids, and a record after the request has `-`;
- the formatter output matches `^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z (INFO|WARNING|ERROR) ([0-9a-f]{32}|-) municipal_assistant`;
- a secret is still redacted in a formatted line.

**Docs:**
- D-038, "Log lines carry a UTC timestamp and the request id";
- technical documentation: the logging and redaction section (grep "redaction");
- the runbook's logs section (point 3): mention the new format;
- the journal.

**Real check:** restart the app, send one `/chat`, and confirm in the log that the line's id equals the `X-Request-ID` header and the newest audit row (`select request_id from audit_log order by id desc limit 1`).

---

## Point 6 — The Latentia logo in the frontend (≈ 1–1.5 h)

**Goal:** the Latentia crest is shown on the sign-in page (large), in the headers of `app.html` and `notice.html` (small, replacing the "L" square), and as the favicon. It stays light, accessible and safe for the 390 px layout.

**Done when:**
- light PNG versions are served from `frontend/src/images/`, each ≤ 30 KB;
- the original is not served;
- all three pages show the logo; the favicon is the crest;
- alt text and size attributes are correct;
- the node tests check the references and sizes;
- the browser checks pass (no overflow at 390 px, no JavaScript error);
- the README is updated with where the logo came from.

**Facts:**
- **The file:** `frontend/src/images/latentia_logo.png`, untracked, 761,629 bytes, 1153×1364 px, RGBA with a transparent background. A crest: gold crown, navy shield with gold and white borders, a gold star in a hexagon, white mountains.
- **The pages:**
  - `login.html`: `<span class="brand-mark" aria-hidden="true">L</span>` in `.login-brand` (around line 17);
  - `notice.html`: the same, around line 18;
  - `app.html`: the top bar `.brand`, around line 19.
- **Favicon:** an inline SVG data URI on line 10 of each page.
- **CSS:** `frontend/src/css/styles.css`, with `.brand-mark` around line 136 and `.login-brand .brand-mark` (40 px) around line 546. The automatic dark mode is in the same file.
- **CSP:** `img-src 'self' data:`, so same-origin images work with no CSP change.
- **Docker:** `app/Dockerfile` copies `frontend/src` (line 35), so anything in `frontend/src` reaches the image.
- **Pillow** is available in the venv (`uv run python -c "import PIL"`).

**Steps:**
1. **Ask the owner, in one line,** who made the logo and that we may use it. Latentia is fictional; this is for the README.
2. **Generate the web versions** with a small script in the scratchpad (Pillow):
   - trim the transparent margins (`alpha.getbbox()`);
   - resize with LANCZOS, keeping the aspect ratio, to heights **48, 96 and 192 px**: `images/latentia-logo-48.png`, `-96.png`, `-192.png`;
   - make the favicons square on a transparent canvas: **32 and 64 px** (`images/favicon-32.png`, `favicon-64.png`), plus an optional 180 px `apple-touch-icon`;
   - `save(optimize=True)`, and check the sizes (≤ 30 KB each).
3. **Move the original out of the served folder:** `frontend/assets-src/latentia_logo.png`, which is not copied into the image. It keeps the image 0.76 MB lighter and the source in git.
4. **HTML:**
   - in the headers, replace the span with `<img class="brand-logo" src="images/latentia-logo-48.png" srcset="images/latentia-logo-48.png 1x, images/latentia-logo-96.png 2x" width="W" height="48" alt="">`. W comes from the trimmed aspect ratio. The alt is empty because the visible text "Latentia Civic Services" follows: screen readers must not read the name twice;
   - on the sign-in page, use the 96/192 versions at a larger size;
   - favicon: `<link rel="icon" type="image/png" sizes="32x32" href="images/favicon-32.png">` plus the 64 px one, replacing the data URI.
5. **CSS:**
   - `.brand-logo { height: 40px; width: auto; display: block; flex: none; }` and `.login-brand .brand-logo { height: 72px; }`;
   - remove the `.brand-mark` rules if nothing else uses them (grep `brand-mark` in `frontend/src`);
   - check the dark theme: the gold edge must stay visible on the dark background.
6. **Tests:**
   - a new `frontend/tests/branding.test.js`: every `<img>` and favicon `href` in `frontend/src/*.html` points to a file that exists; every `<img>` has an `alt` attribute and `width`/`height`; every file in `frontend/src/images/` is ≤ 30 KB; no page keeps the old "L" mark;
   - run `node frontend/tests/browser/notice-flow.browser.mjs` (mock: the 390 px overflow check) and `chat-flow.browser.mjs` (real).
7. **Docs:** `frontend/README.md` (the files table, `images/`, provenance, how the versions were made); a screenshot is not needed.

---

## Point 4 — Browser check of the admin views on the real backend (≈ 45–60 min)

**Goal:** the Administration view (users, audit log) and the documents list work in a real browser against the real backend. Today they have been checked only against the mock (Step 7b note, D-033).

**Done when:**
- `frontend/tests/browser/admin-flow.browser.mjs` passes against the real app;
- any fault it finds is fixed, with a test;
- the docs list the new check.

**Facts:**
- **Users:**
  - admin user `admin`, password `SEED_ADMIN_PASSWORD` in `.env` (created by `db.manage seed-dev`);
  - the help-desk user `helpdesk` serves the negative test;
  - the admin may have to acknowledge the AI notice at first sign-in. `chat-flow.browser.mjs`'s `signIn` already handles `notice.html`; reuse it.
- **API:**
  - `GET /api/admin/users` and `POST /api/admin/users` (201; audit `user_create` with outcomes `ok`, `denied:exists`, `denied:invalid`);
  - `GET /api/admin/audit`;
  - `GET /api/documents` and `GET /api/documents/{id}/pdf`;
  - there is **no endpoint to delete or deactivate a user**: created users stay in the development database. Use a recognisable prefix, `e2e-<timestamp>`, and say so in the docs.
- **The page** (`frontend/src/app.html`):
  - `#view-switch`, hidden unless the user is an admin, with `button.tab[data-view=assistant|admin]`;
  - `#view-admin`: `#user-form` (`#new-username`, `#new-password` minlength 8, `#new-role`), `#user-form-status`, `#users-body`, `#audit-refresh`, `#audit-body`;
  - the documents panel, in the assistant view: `#documents-count`, `#documents-list`.

**Steps:**
1. Copy the DevTools client and helpers from `chat-flow.browser.mjs`, as it did from `notice-flow`. Use `PORT 9335`, the option `--user admin`, and the password in `LATENTIA_ADMIN_PASSWORD` (never printed).
2. **Checks:**
   1. sign in as admin on the real backend (no mock badge);
   2. the view switch is visible, and the Administration view opens;
   3. the users table lists at least `admin` and `helpdesk`, with their roles;
   4. create `e2e-<ts>` with role citizen and a random password generated in the script: a success status appears, and so does the row;
   5. the same username again: an error status, and no new row;
   6. a password that is too short: the browser validation or the server refuses it, and the page shows why;
   7. refresh the audit table: a `user_create` row with outcome `ok` and target `e2e-<ts> (citizen)`, plus the login row;
   8. the documents panel: the count is 12 (development index), and the first link serves `200 application/pdf`;
   9. sign out, then sign in as `helpdesk`: there is no view switch, and `fetch('/api/admin/users')` answers 403;
   10. no JavaScript error and no `Bearer` in the page.
3. **If a check fails:** fix it in `frontend/src/js/app.js` or in the API, and add a node or pytest test for the fault.

**Docs:**
- `frontend/README.md`, the browser checks;
- technical documentation §12, a new row;
- `status.md`;
- remove the "admin views not checked" notes (`CLAUDE.md` Step 7, `status.md`, D-033 consequences, journal).

---

## Point 1 — Compose run with the chat, and the arm64 build (≈ 1.5–2 h; the riskiest point)

**Goal:** Step 9's "done when". The arm64 images build, and the **full** smoke check passes in compose, now that `/chat` exists. The acceptance suite also runs in compose. It is the release rehearsal of D-021, with the chat. It goes last because it rebuilds the image with all the evening's changes.

**Done when:**
- in a fresh compose project with empty volumes: SM-01 GO and acceptance GO;
- Lorenzo's `probe_models.py` passes against Ollama;
- no token in the logs or the results (H9);
- the arm64 images of `app` and `dummy_cases` build and report `aarch64`;
- the rehearsal volumes are removed, and the development stack is back;
- results are recorded (decision addendum and runbook "rehearsed" markers).

**Facts:**
- **`compose.yaml`** (Lorenzo's): `qdrant`, `postgres`, `dummy_cases` (publishes 127.0.0.1:8001), `app` (publishes 127.0.0.1:8000) and `phoenix` (profile `observability`).
- **The app reaches the host** through `host.docker.internal`. The defaults are `LLM_BASE_URL` and `EMBEDDING_BASE_URL`, both `http://host.docker.internal:11434/v1`. `LLM_MODEL` comes from `${LLM_MODEL:-}`.
- **Compose does not forward `CONTEXT_WINDOW`, `RETRIEVED_CONTEXT_BUDGET` or `MAX_OUTPUT_TOKENS`.** In the container the app uses 16,000 / 6,000 / 1,500. Lorenzo did this on purpose for the Spark, where vLLM runs with `--max-model-len 16384` (runbook §1 and §2, around lines 236 and 257). **On this PC, Ollama's window is 8192, so a plain compose run would let Ollama cut long prompts silently** (the D-031 risk).
- **D-021's method:**
  - project `latentia-rehearsal`, empty volumes;
  - stop the development containers first, because the host ports clash;
  - stop the host-run app and dummy (ports 8000 and 8001);
  - the postgres image runs `infra/postgres/init.sql` on a fresh volume.
- **The app container gets no `SEED_*` passwords,** by design. So there are no web users in the rehearsal: the browser checks stay on the host-run stack, and the rehearsal covers the contract endpoints only.

**Steps:**
1. **An override file in the scratchpad** (not in the repo), `rehearsal.override.yaml`:
   ```yaml
   services:
     app:
       environment:
         LLM_MODEL: "qwen3.6:35b-a3b"
         CONTEXT_WINDOW: "8192"
         RETRIEVED_CONTEXT_BUDGET: "3500"
   ```
   The alternative is to raise Ollama's window to 16384 (the `OLLAMA_CONTEXT_LENGTH` user variable, then restart Ollama). That tests the release defaults, at a cost in memory and speed. Choose the override, and tell Lorenzo that a local compose run needs it.
2. **Stop the host-run app and dummy** (the background tasks), then `docker compose stop` (the development project: its volumes stay).
3. **Build and start:**
   - `docker compose -p latentia-rehearsal -f compose.yaml -f <override> build app dummy_cases`;
   - then `... up -d qdrant postgres dummy_cases app`;
   - wait for `/health` 200 on 127.0.0.1:8000. The first model call loads the model and is slow.
4. **Lorenzo's probe** (runbook checklist D3):
   - `docker compose -p latentia-rehearsal -f compose.yaml -f <override> run --rm --no-deps -v "$PWD/infra/vllm:/srv/infra/vllm:ro" app python /srv/infra/vllm/probe_models.py`;
   - expected: config, embed, answer, thinking, read_tool, write_tool and latency all pass. Exit code 0.
5. **Smoke check on the empty index:**
   - `uv run python -m municipal_assistant.acceptance --suite smoke --app-url http://127.0.0.1:8000 --model-config "qwen3.6:35b-a3b (Ollama Q4_K_M), agent-v3, compose rehearsal"`;
   - the runner reads `CASE_SERVICE_URL` and `CASE_SERVICE_TOKEN` from `.env` (127.0.0.1:8001), which is the dummy container;
   - expected: SM-01 GO.
6. **Acceptance:** the same command without `--suite`. Expected: GO. Record the ingestion time against D-021's 67 s; AT-01..AT-03 ingest from empty.
7. **H9:**
   - `docker compose -p latentia-rehearsal logs -t --no-color app > output/rehearsal/app.log`;
   - read the token into a variable from `.env` without printing it, then `grep -c -F "$TOKEN" output/rehearsal/app.log tests/acceptance/results/<new>/*` must print 0 for each file.
8. **arm64,** in the background (slow under emulation, 10–30 min):
   - `docker buildx build --platform linux/arm64 -f app/Dockerfile -t latentia-app:pre-release-arm64 --load .`;
   - the same for `dummy_cases/Dockerfile` (`latentia-dummy-cases:pre-release-arm64`);
   - then `docker run --rm --platform linux/arm64 latentia-app:pre-release-arm64 python -c "import platform; print(platform.machine())"` must print `aarch64`;
   - record the image sizes (D-021: app 325 MB, dummy 236 MB).
9. **Teardown:**
   - `docker compose -p latentia-rehearsal down -v`. **Only that project:** never `down -v` on the default project, which holds the development index and users;
   - then `docker compose up -d qdrant postgres`, and restart the host-run dummy and app if needed.
10. **Docs:**
    - a D-021 addendum or a new decision, "Compose rehearsal with the chat";
    - runbook: the "(rehearsed)" markers on §3–§5, and the override note for local runs;
    - technical documentation §13; `status.md`;
    - `CLAUDE.md`: tick Step 9 if "done when" is met (the Spark run stays open).

**Risks:** the container reaching host Ollama, the first-call model load against the timeouts, and the window mismatch above. If this point stalls, finish it on Wed morning: points 3, 7, 6 and 4 stay done.

---

## After the five points: review, commits, push

1. **Stop and summarise in Italian** for the owner's review: results per point, faults found, tests, what is still open.
2. **When the owner asks, one commit per point** on `feat/pre-release`:
   1. docs: this plan and the status update;
   2. runbook logs;
   3. log context;
   4. logo;
   5. admin browser check (plus fixes);
   6. compose rehearsal (docs, plus fixes);
   7. journal.
3. **When asked, push** `feat/pre-release`, and write the PR description in `output/pr/pr-pre-release.md`.
4. **The message for Lorenzo,** in English, opened with a "Written for:" line in the reply. It covers:
   - what changed;
   - the compose window note for local runs;
   - the vLLM logs to keep;
   - proposals to agree: log rotation in compose (for example json-file 10 MB × 5), Phoenix on Friday with `TRACE_HIDE_PAYLOADS=true`, and removing the 15 obsolete settings from `.env.example` (his open point).
5. **End of day:** `docs/journal/2026-12-0X.md`, our section. Lorenzo writes his own journal files, so add a clearly titled section or a separate file; do not overwrite his.

---

## Next points (from Wed 2 Dec)

### Point 2 — Local vLLM test (half a day; the biggest risk for Friday)

**Done on Wed 2 Dec (D-045).** vLLM 0.34 with Qwen3.5-4B and 9B (same family as Qwen3.6) and bge-m3: probe 7/7, SM-01 GO, acceptance GO 8/8 twice with the 9B. Runbook fixed (`--entrypoint`, B3/B4 with `--gpus all`, `--language-model-only`). Open for Thursday morning: the phase-2 call sometimes repeats the previous turn's answer (browser chat check 6/7 on the 9B); measure sending only the current turn.

**Goal:** before Friday, find what breaks on vLLM. The tool calls, reasoning switched off through `CHAT_EXTRA_BODY`, and the strict JSON answer of phase 2 (guided decoding) have only ever run on Ollama.

**Plan:**
1. **Free the GPU:** stop Ollama's chat model. Ollama loads models on demand, so it can keep serving `bge-m3` for embeddings, or bge-m3 can run on vLLM too.
2. **Run vLLM in Docker with the GPU,** through WSL2: `docker run --gpus all -p 127.0.0.1:8010:8000 vllm/vllm-openai:<tag> --model <small Qwen3 that fits 16 GB, e.g. Qwen/Qwen3-8B-AWQ or Qwen/Qwen3-4B> --max-model-len 16384 --gpu-memory-utilization 0.85 --enable-auto-tool-choice --tool-call-parser <hermes for Qwen3; the runbook uses qwen3_coder for Qwen3.6> --reasoning-parser qwen3`.
   - **Verify** the flags against the docs of the vLLM version in use, and that the build supports the RTX 5080 (Blackwell, sm_120: CUDA 12.8 or newer).
   - Check first that `docker run --rm --gpus all nvidia/cuda:<tag> nvidia-smi` works.
3. **Lorenzo's probe** against it: `LLM_BASE_URL=http://127.0.0.1:8010/v1`, `LLM_MODEL=<served name>`, `CHAT_EXTRA_BODY='{"chat_template_kwargs": {"enable_thinking": false}}'`.
4. **The host-run app** with those variables (and `CONTEXT_WINDOW` equal to `--max-model-len`): acceptance ×2, the AT-04 probe (`output/model-probe/probe_at04.py`), and the browser check.
5. **Record the results** (new decision): what worked, which flags, what to change in the runbook for the Spark.

### Added on Wed 2 Dec

- **Withheld-content review** (D-043) and **paragraph-bounded quarantine** (D-044), at the owner's request after the dirty test uploads.
- **Fallback models** (D-046): Qwen3.5-9B replaces Ministral; the request for the organisers is `docs/organisers-models-request.md`.
- **Release installer** (D-047): `python3 scripts/release.py`, rehearsed end to end.
- **Workflow diagrams** in `docs/journal/diagrams/`, for the documentation and the slides.

### Others (from the list agreed on 1 Dec)

- **5.** The 2 slides and the 5-minute presentation (Step 10). **The owner must be assigned.**
- **8.** Remove the 15 obsolete settings from `.env.example` (D-037 lists them). Small; coordinate with Lorenzo.
- **9.** Baseline of the agent evaluation (D-035) on our GPU, for Lorenzo: `docs/evaluation.md`, `uv run municipal-assistant-agent-eval check`, then a run.
- **10.** Decisions with Lorenzo:
  - the answer format (D-032);
  - log rotation in compose;
  - Phoenix with hidden texts on Friday;
  - whether to move the probe scripts into the repo (they are in `output/model-probe/`, git-ignored).
- **11.** P1, only if time remains after 1–10:
  - the resident policy-only chat: a browser check, ≈ 30 min (the tools are already limited);
  - "Explain my letter": ≈ half a day;
  - the guardrail with admin review (3b): ≈ 1 day;
  - the Streamlit back-office: 1–2 days, proposed for Lorenzo.

  Not all of it fits before Friday.
