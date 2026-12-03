# Frontend

Static HTML, CSS and JavaScript: ES modules, with no build step and no dependencies. In production the FastAPI backend serves these files, and the pages call it (since Step 7b, D-033). For UI work without a backend, an in-browser mock can answer every call instead: add `?mock=1` to the URL.

## Run it with the mock

From the repo root:

```powershell
uv run python -m http.server 8080 --bind 127.0.0.1 --directory frontend/src
```

Then open <http://127.0.0.1:8080/login.html?mock=1>. The `?mock=1` is needed because the pages default to the real backend; it is kept from page to page.

**Demo accounts.** They exist only in the mock:

| Role | Username | Password |
| --- | --- | --- |
| Help desk | `helpdesk` | `helpdesk` |
| Administrator | `admin` | `admin` |
| Resident | `100001` | `resident` |

**Shortcut.** `app.html?demo=helpdesk` (or `admin`, `citizen`) skips the sign-in page. This works only with the mock.

**Information notice.** At the first sign-in every account sees the notice page (`notice.html`) and must tick "I have read and understood" before the assistant opens (D-023). The mock remembers the acknowledgement per account until the tab is closed.

**Things to try in the help-desk chat:**

- `Is the repair on HOU-1042 finished?` A case after an inspection: not completed, so the answer gives no false reassurance.
- `Leave a note for the repairs team`. A proposal card appears; then press Confirm or Cancel.
- `Open a new case: the garden gate hinge is broken`. A new-case proposal.
- `Who is responsible for the domestic water supply?` A policy answer with a citation.
- `What is the mayor's favourite colour?` "Cannot verify", with no citations.
- `HOU-0503` in the case lookup box simulates a case service that is down (503).

The mock keeps its state in `sessionStorage`. Close the tab to reset it.

## User guides

The **Help** button in the top bar opens the guide for the user's role in a dialog:

| Guide | Roles |
| --- | --- |
| `src/manuals/helpdesk.md` | Help desk and administrator |
| `src/manuals/citizen.md` | Resident |

Edit the Markdown and reopen the dialog: the file is fetched on every opening, so no reload is needed.

Supported syntax, kept small on purpose (`src/js/markdown.js`):

- `#`, `##` and `###` headings;
- paragraphs;
- `-` and `1.` lists, one line per item;
- `>` notes;
- `**bold**` and `` `code` ``;
- `[links](https://...)`: absolute `https` URLs only, opened in a new tab. Any other target stays plain text.

Any HTML in a guide is shown as text. The information notice (`src/legal/`) uses the same renderer.

## Information notice

`src/legal/ai-notice-<version>.md` is the short notice shown after sign-in, and `src/legal/ai-notice-<version>-full.md` the full notice with the legal references, shown in a dialog. The backend serves their version and SHA-256 at `GET /api/notice`, and stores both with each acknowledgement.

**Never edit the files of a published version.** A new text is a new version (`NOTICE_VERSION` in `app/src/municipal_assistant/api/notice.py` plus new files): every user is then asked again. A unit test pins the hash of each published version.

## The real backend

The pages use the real backend by default (`DEFAULT_USE_MOCK = false` in `src/js/config.js`). Serve them through the app, which also serves the API, and open <http://127.0.0.1:8000/>. The endpoints are listed in [docs/ui-api.md](../docs/ui-api.md).

## Tests

```powershell
node --test frontend/tests/
```

The tests cover the pure helpers (`format.js`, `notice-flow.js`), the Markdown renderer and the mock, including the write-safety rules and the notice. `forms.test.js` checks that every form posts, so a password never reaches a URL (D-033). `branding.test.js` checks the images: each file a page references exists and is declared with its real size and an `alt`, each served image is at most 30 KB and used by a page, and the old "L" mark is gone. The real backend must pass the same rules (docs/technical-documentation.md §2.3).

**Browser check** (not part of `node --test`: it needs headless Edge or Chrome and a running server). It checks the notice flow in real pages: the disabled button, the dialog and its focus, the redirects, the AI labels, and no horizontal scrolling at 390 px on the sign-in, notice and assistant pages (24 checks on the mock). The 390 px check compares the page's width with `clientWidth`: in mobile emulation `window.innerWidth` grows with wide content, so the earlier check could never fail.

```powershell
node frontend/tests/browser/notice-flow.browser.mjs                 # in-browser mock
$env:LATENTIA_UI_PASSWORD = "..."; node frontend/tests/browser/notice-flow.browser.mjs --real helpdesk
```

`--real` needs an account that has not acknowledged the notice yet; the password is read from the environment and never printed.

**Browser check of the chat** (real backend only). It walks the core scenario through the page, with the real model:
- a cited answer and its PDF page;
- the case list;
- a note proposed, then confirmed with the button;
- a new case proposed, then cancelled;
- "New chat";
- the AI labels, and no token in the page.

It needs the app with `LLM_MODEL`, the dummy case service, the indexed corpus and the development users.

```powershell
$env:LATENTIA_UI_PASSWORD = "..."; node frontend/tests/browser/chat-flow.browser.mjs
```

**Browser check of the admin views** (real backend only; no model needed). As an administrator it checks:
- the view switch and the Administration view;
- the users table, with the roles;
- a new user: the success status, its row and the cleared form;
- the same username again, refused with a reason and no new row;
- a password that is too short: typed by a user, the browser stops it and nothing is sent; set by a script, the server refuses it and the page shows why;
- the audit rows of those attempts and of the sign-in;
- the documents panel against `/api/documents`, and the first document's PDF.

Then, signed in as help desk: no view switch, and 403 from the admin API. No token in the page, no JavaScript error.

```powershell
$env:LATENTIA_ADMIN_PASSWORD = "..."; $env:LATENTIA_UI_PASSWORD = "..."
node frontend/tests/browser/admin-flow.browser.mjs
```

`LATENTIA_ADMIN_PASSWORD` is the administrator's password and `LATENTIA_UI_PASSWORD` the help desk's; neither is printed. **Each run leaves a user behind,** `e2e-<UTC timestamp>` with the role citizen: there is no endpoint to delete or deactivate a user.

**Browser check of withheld content and the password eye** (real backend only; needs the embedding and OCR models, no chat model; D-043). It checks:
- on the sign-in page, the eye button inside the password field: the text shows only while it is held, with the mouse or with Space; the focus stays in the field; the form is never submitted by it;
- as help desk, the upload of a PDF with an injected instruction (written by the script, unique per run): a boxed warning that part was refused and that the administrator must be told, without the withheld text;
- as administrator, the pending count on the Administration tab, the passage as plain text with its reasons and an Open page link, a release cancelled at the confirmation, then reject, release from the Rejected list and reject again, and the audit rows of each decision;
- the eye button in the new-user form, and no JavaScript error.

```powershell
$env:LATENTIA_ADMIN_PASSWORD = "..."; $env:LATENTIA_UI_PASSWORD = "..."
node frontend/tests/browser/quarantine-flow.browser.mjs
```

**Each run leaves one small document in the index,** its passage rejected; rebuild the development index to clear them (`index_corpus data/corpus --recreate`). If your `.env` has comments at the end of the password lines, read the values with a dotenv parser, not with `cut`, or the sign-in fails.

**Browser check of "Explain my letter" / "Explain a letter"** (real backend only; needs the embedding, chat and OCR models; D-048). It checks:
- as resident, the panel "Explain my letter"; a letter written by the script, with an instruction for the assistant, is explained in the chat with the AI label; no warning; the instruction nowhere on the page and not obeyed; a follow-up question answered from the letter; the policy index unchanged;
- as help desk, the panel "Explain a letter" and the warning that part was blocked and reported;
- as administrator, both attempts in the audit log (`letter_flagged`, highlighted), with the checks and no letter text; no JavaScript error.

```powershell
$env:LATENTIA_ADMIN_PASSWORD = "..."; $env:LATENTIA_UI_PASSWORD = "..."; $env:LATENTIA_RESIDENT_PASSWORD = "..."
node frontend/tests/browser/letter-flow.browser.mjs
```

Nothing is left in the index or on disk.

## Files

| File | Role |
| --- | --- |
| `src/login.html`, `src/app.html` | The sign-in page and the assistant page. Panels are shown by role. |
| `src/notice.html` | The information notice, shown after sign-in until it is acknowledged. |
| `src/css/styles.css` | The only stylesheet: design tokens plus an automatic dark mode. |
| `src/js/config.js` | Mock switch, timeouts, upload limit. Public settings only. |
| `src/js/api.js` | The one place that calls the backend (real or mock). Never retries. |
| `src/js/mock.js` | In-browser fake backend implementing docs/ui-api.md. |
| `src/js/app.js`, `src/js/login.js`, `src/js/notice-page.js` | Page controllers. |
| `src/js/notice-flow.js` | Notice helpers: which page to show, the notice_required redirect, text rendering. Unit-tested. |
| `src/js/format.js` | Pure formatting and validation helpers, unit-tested. |
| `src/js/dom.js` | `el()` builder: inserts text only, never HTML. |
| `src/js/password-reveal.js` | The hold-to-reveal eye button inside password fields. |
| `src/js/markdown.js` | Minimal Markdown renderer for the user guides and the notice, unit-tested. |
| `src/manuals/*.md` | User guides shown by the Help button. |
| `src/legal/*.md` | The information notice, one pair of files per version. |
| `src/images/` | The crest at the sizes the pages show, and the favicons (see "Images"). |
| `assets-src/latentia_logo.png` | The crest's original. Kept in git, not served, not in the image (the Dockerfile copies `src/` only). |

## Images

**The Latentia crest:** a gold crown, a navy shield with gold and white borders, a gold star in a hexagon, white mountains. Latentia is a fictional municipality. Provenance and permission to use: **TO CONFIRM** with the frontend and databases owner.

The original (`assets-src/latentia_logo.png`, 1153×1364 px, 762 KB, transparent background) is too heavy to serve. The web versions were made from it with Pillow, on 1 Dec:

1. Pixels with alpha ≤ 16 were made fully transparent (a few invisible specks around the crest), and the image was cropped to the crest: 777×1286 px.
2. Each version was resized with LANCZOS on premultiplied alpha (`RGBa`), so the edges get no dark fringe, and saved with `optimize=True`.

| File | Size (px) | Bytes | Used by |
| --- | --- | --- | --- |
| `latentia-logo-40.png`, `latentia-logo-80.png` | 24×40, 48×80 | 2,411; 7,174 | the top bar of `app.html` and the header of `notice.html`, at 40 px (1x and 2x) |
| `latentia-logo-72.png`, `latentia-logo-144.png` | 44×72, 87×144 | 6,133; 18,180 | the sign-in page, at 72 px (1x and 2x) |
| `favicon-32.png`, `favicon-64.png` | 32×32, 64×64 | 1,794; 5,160 | the favicon of every page: the crest centred on a transparent square |

- **Alt text:** empty, because the visible name "Latentia Civic Services" follows the crest: a screen reader must not read the name twice.
- **Dark mode:** the gold and white borders keep the navy shield visible on the dark background.
- **To change the crest:** replace the original, regenerate the six files at the same sizes, and update the `width` and `height` attributes if the proportions change. `branding.test.js` fails until they match.

## Rules for contributors

- Insert text with `el()` or `textContent`. Never use `innerHTML` with data: model output is untrusted.
- No inline scripts, event attributes or `style` attributes: the pages carry a strict Content-Security-Policy.
- No external fonts, scripts or images: the release machine may be offline.
- Nothing secret in these files: everything here is public.
