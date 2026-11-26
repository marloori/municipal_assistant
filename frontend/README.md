# Frontend

Static HTML, CSS and JavaScript: ES modules, with no build step and no dependencies. In production the FastAPI backend serves these files. Until the backend exists, an in-browser mock answers every call.

## Run it with the mock

From the repo root:

```powershell
uv run python -m http.server 8080 --bind 127.0.0.1 --directory frontend/src
```

Then open <http://127.0.0.1:8080/>.

**Demo accounts.** They exist only in the mock:

| Role | Username | Password |
| --- | --- | --- |
| Help desk | `helpdesk` | `helpdesk` |
| Administrator | `admin` | `admin` |
| Resident | `100001` | `resident` |

**Shortcut.** `app.html?demo=helpdesk` (or `admin`, `citizen`) skips the sign-in page. This works only with the mock.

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
- `**bold**` and `` `code` ``.

Any HTML in a guide is shown as text.

## Switch to the real backend

Set `DEFAULT_USE_MOCK = false` in `src/js/config.js`, or add `?mock=0` to the URL for a single page load. The endpoints are listed in [docs/ui-api.md](../docs/ui-api.md).

## Tests

```powershell
node --test frontend/tests/
```

The tests cover the pure helpers (`format.js`) and the mock, including the write-safety rules. The real backend must pass the same rules (CLAUDE.md §2.3).

## Files

| File | Role |
| --- | --- |
| `src/login.html`, `src/app.html` | The sign-in page and the assistant page. Panels are shown by role. |
| `src/css/styles.css` | The only stylesheet: design tokens plus an automatic dark mode. |
| `src/js/config.js` | Mock switch, timeouts, upload limit. Public settings only. |
| `src/js/api.js` | The one place that calls the backend (real or mock). Never retries. |
| `src/js/mock.js` | In-browser fake backend implementing docs/ui-api.md. |
| `src/js/app.js`, `src/js/login.js` | Page controllers. |
| `src/js/format.js` | Pure formatting and validation helpers, unit-tested. |
| `src/js/dom.js` | `el()` builder: inserts text only, never HTML. |
| `src/js/markdown.js` | Minimal Markdown renderer for the user guides, unit-tested. |
| `src/manuals/*.md` | User guides shown by the Help button. |

## Rules for contributors

- Insert text with `el()` or `textContent`. Never use `innerHTML` with data: model output is untrusted.
- No inline scripts, event attributes or `style` attributes: the pages carry a strict Content-Security-Policy.
- No external fonts, scripts or images: the release machine may be offline.
- Nothing secret in these files: everything here is public.
