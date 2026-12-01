// Browser check of the Administration view and the documents panel on the real backend
// (point 4 of docs/plan-pre-release.md), in headless Edge or Chrome.
//
// Until 1 Dec these views had been checked only against the mock. As an administrator, the
// script opens the Administration view, reads the users table, creates a user, tries the
// same username again and a password that is too short (typed by a user, then set by a
// script so that only the server can refuse it), reads the audit rows those attempts left,
// and opens a document from the documents panel. Then it signs in as help desk and checks
// that the Administration view and the admin API are closed to that role. It also checks
// that no token reaches the page and that the page throws no JavaScript error.
//
// It needs the app on :8000 with PostgreSQL and the development users (db.manage seed-dev)
// and an indexed corpus. No chat model is used.
//
// **It leaves one user behind:** there is no endpoint to delete or deactivate a user, so
// each run creates `e2e-<UTC timestamp>` with the role citizen in the development database.
//
// Usage, from the repo root:
//   $env:LATENTIA_ADMIN_PASSWORD = "..."; $env:LATENTIA_UI_PASSWORD = "..."
//   node frontend/tests/browser/admin-flow.browser.mjs
// LATENTIA_ADMIN_PASSWORD is the administrator's password, LATENTIA_UI_PASSWORD the help-desk
// user's. Both are read from the environment and never printed. The new user's password is
// random and never printed either.
// Options: --admin <name> (default admin), --staff <name> (default helpdesk), --base <url>,
// --browser <path>. The DevTools client and the helpers repeat those of chat-flow.browser.mjs.
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const args = process.argv.slice(2);
const option = (name, fallback) => {
  const index = args.indexOf(name);
  return index >= 0 ? args[index + 1] : fallback;
};
const BASE = option("--base", "http://127.0.0.1:8000");
const ADMIN = option("--admin", "admin");
const STAFF = option("--staff", "helpdesk");
const BROWSER = option("--browser", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe");
const PORT = 9335;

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

/** Sign in through the page; acknowledge the notice if it is shown; wait for the app. */
async function signIn(cdp, username, password) {
  await cdp.send("Page.navigate", { url: `${BASE}/login.html` });
  // "complete": the module script has run and bound the form (see chat-flow.browser.mjs).
  await waitFor(
    cdp,
    "location.pathname.endsWith('/login.html') && document.readyState === 'complete'",
    "login page loaded",
  );
  await cdp.value(`(() => {
    document.getElementById("username").value = ${js(username)};
    document.getElementById("password").value = ${js(password)};
    document.getElementById("login-form").requestSubmit();
    return true;
  })()`);
  await waitFor(cdp, "/\\/(app|notice)\\.html$/.test(location.pathname)", `signed in as ${username}`, 15_000);
  if (await cdp.value("location.pathname.endsWith('/notice.html')")) {
    await waitFor(cdp, "document.getElementById('notice-check') !== null", "notice box");
    await cdp.value("document.getElementById('notice-check').click(), true");
    await cdp.value("document.getElementById('notice-continue').click(), true");
    await waitFor(cdp, "location.pathname.endsWith('/app.html')", "app after the notice", 15_000);
  }
  await waitFor(cdp, "document.querySelector('#chat-log .chat-notice') !== null", "assistant page ready");
}

/** The cells of every row of a table body, as text. */
const rowsOf = (tbodyId) =>
  `[...document.querySelectorAll("#${tbodyId} tr")].map((tr) => [...tr.cells].map((td) => td.textContent))`;

/** Count the page's POSTs to /api/admin/users from now on (window.__posts). */
const countUserPosts = `(() => {
  if (window.__posts === undefined) {
    window.__posts = 0;
    const original = window.fetch;
    window.fetch = (input, init) => {
      if (String(input).includes("/api/admin/users") && init?.method === "POST") window.__posts += 1;
      return original(input, init);
    };
  }
  return true;
})()`;

/** Fill the new-user form from a script: the browser's length checks do not apply then. */
async function fillByScript(cdp, username, password, role) {
  await cdp.value(`(() => {
    document.getElementById("new-username").value = ${js(username)};
    document.getElementById("new-password").value = ${js(password)};
    document.getElementById("new-role").value = ${js(role)};
    return true;
  })()`);
}

/** Type into a field as a user would (the browser's length checks apply only to user edits). */
async function typeInto(cdp, id, text) {
  await cdp.value(`(() => { const input = document.getElementById(${js(id)}); input.value = ""; input.focus(); return true; })()`);
  await cdp.send("Input.insertText", { text });
}

/** Submit the new-user form and return the status line it leaves (empty if none). */
async function submitUserForm(cdp, expectAnswer = true) {
  await cdp.value("document.getElementById('user-form-status').textContent = '', true");
  await cdp.value("document.getElementById('user-form').requestSubmit(), true");
  if (expectAnswer) {
    await waitFor(cdp, "document.getElementById('user-form-status').textContent !== ''", "the form status", 10_000);
  } else {
    await sleep(800);
  }
  return cdp.value(`({
    text: document.getElementById("user-form-status").textContent,
    kind: document.getElementById("user-form-status").className,
  })`);
}

async function run(cdp) {
  const adminPassword = process.env.LATENTIA_ADMIN_PASSWORD;
  const staffPassword = process.env.LATENTIA_UI_PASSWORD;
  if (!adminPassword || !staffPassword) throw new Error("Set LATENTIA_ADMIN_PASSWORD and LATENTIA_UI_PASSWORD");

  // 1. Sign in as the administrator, on the real backend.
  await signIn(cdp, ADMIN, adminPassword);
  check("signed in as admin on the real backend", await cdp.value("document.getElementById('mock-badge').hidden"));

  // 2. The view switch is offered, and Administration opens.
  check("the view switch is shown to the admin", await cdp.value("!document.getElementById('view-switch').hidden"));
  await cdp.value("document.querySelector('#view-switch [data-view=admin]').click(), true");
  await waitFor(
    cdp,
    "!document.getElementById('view-admin').hidden && document.getElementById('view-assistant').hidden",
    "the Administration view",
  );
  check(
    "Administration opens the admin view and marks its tab",
    (await cdp.value("document.querySelector('#view-switch [data-view=admin]').getAttribute('aria-pressed')")) === "true",
  );

  // 3. The users table lists the development users with their roles.
  await waitFor(cdp, `${rowsOf("users-body")}.length >= 2`, "the users table");
  let users = await cdp.value(rowsOf("users-body"));
  const roleOf = (rows, name) => rows.find((row) => row[0] === name)?.[1];
  check(
    "the users table lists admin and helpdesk with their roles",
    roleOf(users, ADMIN) === "Administrator" && roleOf(users, STAFF) === "Help desk",
    `${users.length} users`,
  );

  // 4. Create a user: a success status, the new row, a cleared form.
  await cdp.value(countUserPosts);
  const username = `e2e-${new Date().toISOString().replace(/\D/g, "").slice(0, 14)}`;
  await fillByScript(cdp, username, randomUUID(), "citizen");
  const created = await submitUserForm(cdp);
  check(
    "creating a user shows a success status",
    created.text === `User ${username} created as Resident.` && created.kind.includes("form-status-success"),
    created.text,
  );
  await waitFor(cdp, `${rowsOf("users-body")}.some((row) => row[0] === ${js(username)})`, "the new user's row");
  users = await cdp.value(rowsOf("users-body"));
  const row = users.find((cells) => cells[0] === username);
  check("the new user's row shows the role and the active flag", row?.[1] === "Resident" && row?.[2] === "Yes", row?.join(" | "));
  check(
    "the form is cleared after the save",
    await cdp.value("document.getElementById('new-username').value === '' && document.getElementById('new-password').value === ''"),
  );

  // 5. The same username again: an error status, and no new row.
  await fillByScript(cdp, username, randomUUID(), "citizen");
  const duplicate = await submitUserForm(cdp);
  check(
    "the same username again is refused with a reason",
    /already exists/.test(duplicate.text) && duplicate.kind.includes("form-status-error"),
    duplicate.text,
  );
  check("no row is added for the duplicate", (await cdp.value(rowsOf("users-body"))).length === users.length);

  // 6. A password that is too short.
  // a) Typed by a user: the browser refuses the form, says why, and sends nothing.
  const postsBefore = await cdp.value("window.__posts");
  await typeInto(cdp, "new-username", `${username}-b`);
  await typeInto(cdp, "new-password", "short7!");
  const blocked = await submitUserForm(cdp, false);
  const why = await cdp.value("document.getElementById('new-password').validationMessage");
  check(
    "a short password typed by a user is stopped by the browser, with a reason",
    (await cdp.value("document.getElementById('new-password').validity.tooShort")) && why !== "" && blocked.text === "",
    why,
  );
  check("nothing is sent for it", (await cdp.value("window.__posts")) === postsBefore);
  // b) Set by a script, as an old browser or a crafted request would: the server refuses it.
  await fillByScript(cdp, `${username}-c`, "short7!", "citizen");
  const refused = await submitUserForm(cdp);
  check(
    "the server refuses a short password, and the page shows why",
    /at least 8 characters/.test(refused.text) && refused.kind.includes("form-status-error"),
    refused.text,
  );
  check("no row is added for the short passwords", (await cdp.value(rowsOf("users-body"))).length === users.length);

  // 7. The audit log shows the attempts, newest first, and the sign-in.
  // The table already holds the rows read after the creation: empty it first, so the wait
  // below sees only the rows of this refresh (the refused attempts came after that read).
  await cdp.value("document.getElementById('audit-body').replaceChildren(), true");
  await cdp.value("document.getElementById('audit-refresh').click(), true");
  await waitFor(cdp, `${rowsOf("audit-body")}.some((row) => row[5] === "denied:invalid")`, "the refreshed audit rows");
  const audit = await cdp.value(rowsOf("audit-body"));
  // Columns: time, user, role, action, target, outcome.
  const has = (action, outcome, target) =>
    audit.some((r) => r[1] === ADMIN && r[3] === action && r[5] === outcome && (target === undefined || r[4] === target));
  check("the audit log records the user creation", has("user_create", "ok", `${username} (citizen)`));
  check("the audit log records the refused duplicate", has("user_create", "denied:exists", username));
  check("the audit log records the refused short password", has("user_create", "denied:invalid"));
  check("the audit log records the admin's sign-in", has("login", "ok"));

  // 8. The documents panel (assistant view): the count matches the API, and a document opens.
  await cdp.value("document.querySelector('#view-switch [data-view=assistant]').click(), true");
  await waitFor(cdp, "!document.getElementById('view-assistant').hidden", "the assistant view");
  const api = await cdp.value("fetch('/api/documents').then((r) => r.json()).then((list) => list.length)");
  const panel = await cdp.value(`({
    count: Number(document.getElementById("documents-count").textContent),
    items: document.querySelectorAll("#documents-list li").length,
    first: document.querySelector("#documents-list .document-meta")?.textContent ?? "",
  })`);
  check(
    "the documents panel counts every indexed document",
    api > 0 && panel.count === api && panel.items === api,
    `${panel.count} shown, ${api} from the API`,
  );
  const documentId = (panel.first.match(/doc-[0-9a-f]{16}/) ?? [])[0];
  const pdf = documentId
    ? await cdp.value(`fetch(${js(`/api/documents/${documentId}/pdf`)}).then((r) => r.status + " " + r.headers.get("content-type"))`)
    : "no document id in the panel";
  check("the first listed document serves its PDF", pdf === "200 application/pdf", pdf);

  // 9. The help desk sees no Administration view, and the admin API refuses it.
  await cdp.value("document.getElementById('logout-button').click(), true");
  await waitFor(cdp, "location.pathname.endsWith('/login.html')", "signed out");
  await signIn(cdp, STAFF, staffPassword);
  check(
    "the help desk sees no view switch and no Administration view",
    await cdp.value("document.getElementById('view-switch').hidden && document.getElementById('view-admin').hidden"),
  );
  const forbidden = await cdp.value(`Promise.all([
    fetch("/api/admin/users").then((r) => r.status),
    fetch("/api/admin/audit").then((r) => r.status),
    fetch("/api/admin/users", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: ${js(`${username}-d`)}, password: "long-enough-1", role: "admin" }) }).then((r) => r.status),
  ])`);
  check("the admin API answers 403 to the help desk", forbidden.every((code) => code === 403), forbidden.join(", "));

  // 10. No credential reaches the page.
  check("no Bearer token in the page", !(await cdp.value("document.documentElement.outerHTML.includes('Bearer')")));
}

async function main() {
  const profile = mkdtempSync(join(tmpdir(), "latentia-admin-"));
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
