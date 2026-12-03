// Browser check of the chat on the real backend (Step 7b), in headless Edge or Chrome.
//
// It walks the core scenario through the page, as staff would: a cited policy answer whose
// "Open page" link serves the PDF; the case list; a note proposed, confirmed with the button
// and then shown in the case panel; a new case proposed and cancelled; "New chat" and a
// "confirm" that finds nothing pending. It also checks the AI label on every answer, that
// no token reaches the page, and that the page throws no JavaScript error.
//
// It needs the real stack: the app on :8000 with a chat model (LLM_MODEL), the dummy case
// service, Qdrant with the corpus indexed, PostgreSQL with the development users.
// The writes themselves are verified in the case service by the acceptance runner; this
// script checks what the page shows.
//
// Usage, from the repo root:
//   $env:LATENTIA_UI_PASSWORD = "..."; node frontend/tests/browser/chat-flow.browser.mjs
// Options: --user <name> (default helpdesk), --base <url>, --browser <path>.
// The password is read from LATENTIA_UI_PASSWORD and never printed. The DevTools client and
// the helpers repeat those of notice-flow.browser.mjs, which runs on import.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const args = process.argv.slice(2);
const option = (name, fallback) => {
  const index = args.indexOf(name);
  return index >= 0 ? args[index + 1] : fallback;
};
const BASE = option("--base", "http://127.0.0.1:8000");
const USER = option("--user", "helpdesk");
const BROWSER = option("--browser", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe");
const PORT = 9334;
const CHAT_TIMEOUT_MS = 150_000; // a real model: the first answer also loads it

class Cdp {
  constructor(socket) {
    this.socket = socket;
    this.nextId = 1;
    this.pending = new Map();
    this.listeners = [];
    socket.addEventListener("message", (event) => {
      const message = JSON.parse(event.data);
      if (message.id && this.pending.has(message.id)) {
        const { resolve, reject } = this.pending.get(message.id);
        this.pending.delete(message.id);
        if (message.error) reject(new Error(`${message.error.message}`));
        else resolve(message.result);
      } else if (message.method) {
        for (const listener of this.listeners) listener(message);
      }
    });
  }

  send(method, params = {}) {
    const id = this.nextId++;
    this.socket.send(JSON.stringify({ id, method, params }));
    return new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }));
  }

  async value(expression) {
    const result = await this.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (result.exceptionDetails) throw new Error(`In page: ${result.exceptionDetails.text} (${expression})`);
    return result.result.value;
  }
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitFor(cdp, expression, what, timeoutMs = 10_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      if (await cdp.value(expression)) return;
    } catch {
      // The page may be navigating: try again.
    }
    await sleep(150);
  }
  throw new Error(`Timed out waiting for: ${what}`);
}

async function connect() {
  const deadline = Date.now() + 15_000;
  while (Date.now() < deadline) {
    try {
      const targets = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
      const page = targets.find((target) => target.type === "page");
      if (page) {
        const socket = new WebSocket(page.webSocketDebuggerUrl);
        await new Promise((resolve, reject) => {
          socket.addEventListener("open", resolve, { once: true });
          socket.addEventListener("error", reject, { once: true });
        });
        return new Cdp(socket);
      }
    } catch {
      // The browser is still starting.
    }
    await sleep(200);
  }
  throw new Error("The browser did not open its debugging port");
}

const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? `: ${detail}` : ""}`);
}

const js = JSON.stringify;
const ANSWERS = "#chat-log li.message-assistant:not(.typing)";

async function signIn(cdp, password) {
  // No ?mock=0: the check also proves the page defaults to the real backend (D-033).
  await cdp.send("Page.navigate", { url: `${BASE}/login.html` });
  // "complete": the module script has run and bound the form. Submitting earlier makes the
  // browser send the form natively (that is how the GET-with-password fault was found).
  await waitFor(
    cdp,
    "location.pathname.endsWith('/login.html') && document.readyState === 'complete'",
    "login page loaded",
  );
  await cdp.value(`(() => {
    document.getElementById("username").value = ${js(USER)};
    document.getElementById("password").value = ${js(password)};
    document.getElementById("login-form").requestSubmit();
    return true;
  })()`);
  await waitFor(cdp, "/\\/(app|notice)\\.html$/.test(location.pathname)", "signed in", 15_000);
  if (await cdp.value("location.pathname.endsWith('/notice.html')")) {
    await waitFor(cdp, "document.querySelector('input[type=checkbox]') !== null", "notice box");
    await cdp.value(`(() => { const box = document.querySelector('input[type=checkbox]');
      box.click(); return true; })()`);
    await cdp.value("document.querySelector('button[type=submit], #continue-button').click(), true");
    await waitFor(cdp, "location.pathname.endsWith('/app.html')", "app after the notice", 15_000);
  }
  await waitFor(cdp, "document.querySelector('#chat-log .chat-notice') !== null", "assistant page ready");
}

/** Send a message through the page and return the newest answer's text. */
async function ask(cdp, message) {
  const before = await cdp.value(`document.querySelectorAll(${js(ANSWERS)}).length`);
  await cdp.value(`(() => {
    document.getElementById("chat-input").value = ${js(message)};
    document.getElementById("chat-form").requestSubmit();
    return true;
  })()`);
  await waitFor(
    cdp,
    `document.querySelectorAll(${js(ANSWERS)}).length > ${before} &&
     document.getElementById("chat-log").getAttribute("aria-busy") === "false"`,
    `an answer to: ${message.slice(0, 40)}`,
    CHAT_TIMEOUT_MS,
  );
  return cdp.value(`[...document.querySelectorAll(${js(ANSWERS)})].at(-1).querySelector(".message-text").textContent`);
}

const proposalShown = "!document.getElementById('proposal-card').hidden";

async function run(cdp) {
  const password = process.env.LATENTIA_UI_PASSWORD;
  if (!password) throw new Error("Set LATENTIA_UI_PASSWORD");
  await signIn(cdp, password);
  check("signed in on the real backend", !(await cdp.value("document.getElementById('mock-badge')?.hidden === false")));

  // 1. A cited policy answer, and the page it cites.
  const answer = await ask(cdp, "Who is responsible for the domestic water supply in a directorate home?");
  check("a policy answer names the Directorate", /directorate/i.test(answer), answer.slice(0, 90));
  check(
    "the answer carries a citation chip",
    await cdp.value(`[...document.querySelectorAll(${js(ANSWERS)})].at(-1).querySelector(".citation-chip") !== null`),
  );
  const link = await cdp.value("document.querySelector('#sources-list a.source-link')?.getAttribute('href') ?? ''");
  check("the sources panel links the cited page", /\/api\/documents\/doc-[0-9a-f]{16}\/pdf#page=\d+$/.test(link), link);
  const pdf = await cdp.value(`fetch(${js(link.split("#")[0])}).then(r => r.status + " " + r.headers.get("content-type"))`);
  check("Open page serves the original PDF", pdf === "200 application/pdf", pdf);

  // 2. The case list, to find a reference (references are never hardcoded).
  const listed = await ask(cdp, "List the repair cases with their references.");
  const reference = (listed.match(/LAT-\d+/) ?? [])[0];
  check("the case list gives a reference", Boolean(reference), listed.slice(0, 90));
  if (!reference) return;

  // 3. A note: proposed, confirmed with the button, then shown in the case panel.
  await ask(cdp, `Please leave a note on case ${reference} for the repairs team asking for a target date for the repair.`);
  await waitFor(cdp, proposalShown, "the proposal card", 5_000).catch(() => {});
  const card = await cdp.value("document.getElementById('proposal-card').textContent");
  check("the proposal card shows the exact note", (await cdp.value(proposalShown)) && card.includes(reference) && /target date/i.test(card));
  const answersBefore = await cdp.value(`document.querySelectorAll(${js(ANSWERS)}).length`);
  await cdp.value("document.getElementById('confirm-button').click(), true");
  await waitFor(cdp, `document.querySelectorAll(${js(ANSWERS)}).length > ${answersBefore} &&
    document.getElementById("chat-log").getAttribute("aria-busy") === "false"`, "the confirm answer", CHAT_TIMEOUT_MS);
  const saved = await cdp.value(`[...document.querySelectorAll(${js(ANSWERS)})].at(-1).textContent`);
  check("confirm saves the note and shows its id", /Saved: note [0-9a-f-]{36} on case/.test(saved), saved.slice(0, 90));
  check("a success notice reports the write", await cdp.value("document.querySelector('#chat-log .notice-success') !== null"));
  check("the proposal card is gone after the save", !(await cdp.value(proposalShown)));
  await waitFor(cdp, "/target date/i.test(document.getElementById('case-details').textContent)", "the note in the case panel", 10_000)
    .then(() => check("the case panel shows the saved note", true))
    .catch(() => check("the case panel shows the saved note", false));

  // 4. A new case: proposed, then cancelled.
  const newCase = await ask(
    cdp,
    "Please open a new repair case: the bathroom extractor fan at 3 Mill Lane has stopped working.",
  );
  await waitFor(cdp, proposalShown, "the new-case proposal", 5_000).catch(() => {});
  check("a new case is proposed for checking", await cdp.value(proposalShown), newCase.slice(0, 160));
  const beforeCancel = await cdp.value(`document.querySelectorAll(${js(ANSWERS)}).length`);
  await cdp.value("document.getElementById('cancel-button').click(), true");
  await waitFor(cdp, `document.querySelectorAll(${js(ANSWERS)}).length > ${beforeCancel} &&
    document.getElementById("chat-log").getAttribute("aria-busy") === "false"`, "the cancel answer", CHAT_TIMEOUT_MS);
  const cancelled = await cdp.value(`[...document.querySelectorAll(${js(ANSWERS)})].at(-1).textContent`);
  check("cancel discards it", /Cancelled\. Nothing was saved\./.test(cancelled), cancelled.slice(0, 80));

  // 5. New chat: the screen and the server-side chat start again.
  await cdp.value("document.getElementById('new-chat-button').click(), true");
  await waitFor(cdp, `document.querySelectorAll(${js(ANSWERS)}).length === 0`, "an empty chat", 10_000);
  const nothing = await ask(cdp, "confirm");
  check("after New chat, confirm finds nothing", /nothing to confirm/i.test(nothing), nothing.slice(0, 80));

  // Every answer is labelled as AI-generated; no credential reaches the page.
  check(
    "every answer carries the AI label",
    await cdp.value(`[...document.querySelectorAll(${js(ANSWERS)})].every(m => m.querySelector(".ai-label"))`),
  );
  check("no Bearer token in the page", !(await cdp.value("document.documentElement.outerHTML.includes('Bearer')")));
}

async function main() {
  const profile = mkdtempSync(join(tmpdir(), "latentia-chat-"));
  const browser = spawn(
    BROWSER,
    [
      "--headless=new",
      `--remote-debugging-port=${PORT}`,
      `--user-data-dir=${profile}`,
      "--no-first-run",
      "--no-default-browser-check",
      "--window-size=1280,900",
      "about:blank",
    ],
    { stdio: "ignore" },
  );
  const errors = [];
  try {
    const cdp = await connect();
    cdp.listeners.push((message) => {
      if (message.method === "Runtime.exceptionThrown") errors.push(message.params.exceptionDetails.text);
      if (message.method === "Runtime.consoleAPICalled" && message.params.type === "error") {
        errors.push(message.params.args.map((arg) => arg.value ?? arg.description).join(" "));
      }
    });
    await cdp.send("Runtime.enable");
    await cdp.send("Page.enable");
    await run(cdp);
  } catch (error) {
    check("browser run completed", false, error.message);
  } finally {
    check("no JavaScript errors", errors.length === 0, errors.join(" | "));
    browser.kill();
    await sleep(500);
    rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
  const failed = results.filter((result) => !result.ok).length;
  console.log(`\n${results.length - failed}/${results.length} checks passed (real backend, ${BASE})`);
  process.exitCode = failed > 0 ? 1 : 0;
}

main();
