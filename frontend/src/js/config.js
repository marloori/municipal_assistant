/**
 * Front-end settings.
 *
 * Everything in this folder is served to the browser: never put secrets here.
 */

const params = new URLSearchParams(window.location.search);

// The real backend by default since Step 7b (D-033). The in-browser mock stays for UI work
// without a backend: open a page with ?mock=1 (the badge "Mock backend" then shows).
const DEFAULT_USE_MOCK = false;
export const USE_MOCK = params.has("mock") ? params.get("mock") !== "0" : DEFAULT_USE_MOCK;

// Mock only: ?demo=helpdesk|admin|citizen signs in directly, to review a role quickly.
export const DEMO_ROLE = USE_MOCK ? params.get("demo") : null;

// Checked in the page only to give a friendly message; the server enforces its own limit.
export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;

export const DEFAULT_TIMEOUT_MS = 15_000;
// The agent may call several tools (search, case lookups) before it answers.
export const CHAT_TIMEOUT_MS = 120_000;
// POST /api/letters/explain reads the letter (OCR, up to 60 s), then runs a chat turn.
export const LETTER_TIMEOUT_MS = 200_000;
// POST /documents is synchronous: OCR of a scanned PDF can take a while.
export const UPLOAD_TIMEOUT_MS = 300_000;
