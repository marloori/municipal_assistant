// Browser check of the information-notice flow (D-023), in headless Edge or Chrome.
//
// The unit tests (node --test frontend/tests/) cover the logic; this script
// checks what only a real page shows: the notice screen, the disabled button,
// the modal and its focus, the redirects, the AI labels, and the 390 px layout.
// It is not part of `node --test` (it needs a browser and a running server).
//
// Usage, from the repo root, with the app serving the frontend on :8000:
//   node frontend/tests/browser/notice-flow.browser.mjs                       # in-browser mock
//   $env:LATENTIA_UI_PASSWORD = "..."; node frontend/tests/browser/notice-flow.browser.mjs --real helpdesk
//
// --real <username> signs in against the real backend. The password is read
// from LATENTIA_UI_PASSWORD and never printed. The user must not have
// acknowledged the notice yet (the script checks the first sign-in).
// Options: --base <url> (default http://127.0.0.1:8000), --browser <path>.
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
const REAL_USER = option("--real", null);
const BROWSER = option("--browser", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe");
const PORT = 9333;
const QUERY = REAL_USER ? "?mock=0" : "?mock=1";

// ---------- Minimal DevTools-protocol client ----------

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

  /** Evaluate an expression in the page and return its value (promises are awaited). */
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
    await sleep(100);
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

// ---------- Checks ----------

const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: Boolean(ok), detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? `: ${detail}` : ""}`);
}

const js = JSON.stringify;
// Parenthesised: callers append .includes(...), which would otherwise bind to "" only.
const text = (selector) => `(document.querySelector(${js(selector)})?.textContent ?? "")`;
const click = (selector) => `document.querySelector(${js(selector)}).click(), true`;
const path = () => "location.pathname";

async function go(cdp, page) {
  await cdp.send("Page.navigate", { url: `${BASE}/${page}${QUERY}` });
  await waitFor(cdp, `${path()}.endsWith(${js(`/${page}`)}) && document.readyState === "complete"`, page);
}

async function signIn(cdp, username, password) {
  await go(cdp, "login.html");
  await waitFor(cdp, "document.getElementById('login-form') !== null", "login form");
  await cdp.value(`(() => {
    document.getElementById("username").value = ${js(username)};
    document.getElementById("password").value = ${js(password)};
    document.getElementById("login-form").requestSubmit();
    return true;
  })()`);
}

/** The assistant page has bound its handlers: its welcome notice is on screen. */
const appReady = (cdp) => waitFor(cdp, "document.querySelector('#chat-log .chat-notice') !== null", "assistant page ready");

/**
 * No horizontal scrolling at a phone's width (390 px) on the page now open.
 *
 * Compared with clientWidth, not window.innerWidth: in mobile emulation the layout
 * viewport grows to fit wide content, so innerWidth grows with it and the check could
 * never fail (a 600 px element gave scrollWidth = innerWidth = 616; clientWidth stays 390).
 */
async function fitsAt390(cdp) {
  await cdp.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await sleep(200);
  const fits = await cdp.value("document.documentElement.scrollWidth <= document.documentElement.clientWidth");
  await cdp.send("Emulation.clearDeviceMetricsOverride");
  return fits;
}

async function pressEscape(cdp) {
  for (const type of ["keyDown", "keyUp"]) {
    await cdp.send("Input.dispatchKeyEvent", { type, key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
  }
}

async function run(cdp) {
  const user = REAL_USER ?? "helpdesk";
  const password = REAL_USER ? process.env.LATENTIA_UI_PASSWORD : "helpdesk";
  if (!password) throw new Error("Set LATENTIA_UI_PASSWORD for --real");

  // 0. The sign-in page, with the large crest, fits a phone's width.
  await go(cdp, "login.html");
  check("no horizontal overflow at 390 px on the sign-in page", await fitsAt390(cdp));

  // 1. The first sign-in leads to the notice, not to the assistant.
  await signIn(cdp, user, password);
  await waitFor(cdp, `${path()}.endsWith("/notice.html")`, "notice page after sign-in");
  check("first sign-in opens the notice page", true);

  await waitFor(cdp, `${text("#notice-summary")}.includes("artificial-intelligence system")`, "short notice text");
  check("the short notice is shown", true);
  check("the summary contains no element from the text as HTML", (await cdp.value("document.querySelectorAll('#notice-summary script, #notice-summary img').length")) === 0);

  // 2. Continue stays disabled until the box is ticked.
  const disabled = () => cdp.value("document.getElementById('notice-continue').disabled");
  check("Continue is disabled at first", await disabled());
  check("the box starts unticked", (await cdp.value("document.getElementById('notice-check').checked")) === false);
  await cdp.value(click("#notice-check"));
  check("ticking the box enables Continue", (await disabled()) === false);
  await cdp.value(click("#notice-check"));
  check("unticking disables it again", await disabled());
  check("staff see no Decline button", (await cdp.value("document.querySelector('[id*=decline]') === null")) === true);

  // 3. The modal: opens, shows the references with https links only, closes with Esc, gives focus back.
  await cdp.value("document.getElementById('notice-full-button').focus(), true");
  await cdp.value(click("#notice-full-button"));
  await waitFor(cdp, `${text("#notice-dialog-content")}.includes("Legal references")`, "full notice in the modal");
  check("the modal opens with the full notice", await cdp.value("document.getElementById('notice-dialog').open"));
  const links = await cdp.value("[...document.querySelectorAll('#notice-dialog-content a')].map((a) => a.href)");
  check("the references link to the official texts over https", links.length >= 2 && links.every((href) => href.startsWith("https://")), `${links.length} links`);
  check("focus moves into the modal", await cdp.value("document.getElementById('notice-dialog').contains(document.activeElement)"));
  await pressEscape(cdp);
  await waitFor(cdp, "!document.getElementById('notice-dialog').open", "modal closed by Esc");
  check("Esc closes the modal and focus returns to its button", (await cdp.value("document.activeElement?.id")) === "notice-full-button");

  // 4. Narrow screen: no horizontal scrolling.
  check("no horizontal overflow at 390 px on the notice page", await fitsAt390(cdp));

  // 5. Acknowledge, then the assistant opens with its permanent AI disclosure.
  await cdp.value(click("#notice-check"));
  await cdp.value(click("#notice-continue"));
  await waitFor(cdp, `${path()}.endsWith("/app.html")`, "assistant page after the acknowledgement");
  check("Continue opens the assistant", true);
  await appReady(cdp);
  check("no horizontal overflow at 390 px on the assistant page", await fitsAt390(cdp));
  await waitFor(cdp, `${text(".ai-disclosure")}.includes("AI system.")`, "AI disclosure line");
  check("the AI disclosure line is shown above the message box", await cdp.value("document.querySelector('.ai-disclosure').nextElementSibling.id === 'chat-form'"));

  if (!REAL_USER) {
    // The mock answers /chat; the real /chat arrives with Step 6.
    await cdp.value(`(() => {
      document.getElementById("chat-input").value = "Who is responsible for the water supply?";
      document.getElementById("chat-form").requestSubmit();
      return true;
    })()`);
    await waitFor(cdp, "document.querySelector('.message-assistant .ai-label') !== null", "assistant answer");
    check("every assistant message is labelled AI-generated", (await cdp.value(text(".message-assistant .ai-label"))).startsWith("AI-generated"));
    check("user messages carry no AI label", await cdp.value("document.querySelector('.message-user .ai-label') === null"));
  }

  // 6. The full notice can be reopened at any time, and focus comes back.
  await cdp.value("document.getElementById('notice-button').focus(), true");
  await cdp.value(click("#notice-button"));
  await waitFor(cdp, `${text("#notice-dialog-content")}.includes("Legal references")`, "notice reopened from the app");
  await cdp.value(click("#notice-dialog-close"));
  await waitFor(cdp, "!document.getElementById('notice-dialog').open", "modal closed");
  check("the notice reopens from the assistant page and focus returns", (await cdp.value("document.activeElement?.id")) === "notice-button");

  // 7. The UI endpoints answer now; the next sign-in goes straight to the assistant.
  check("a UI endpoint answers after the acknowledgement", REAL_USER ? (await cdp.value("fetch('/api/documents').then((r) => r.status)")) === 200 : true);
  await cdp.value(click("#logout-button"));
  await waitFor(cdp, `${path()}.endsWith("/login.html")`, "login page after sign-out");
  await signIn(cdp, user, password);
  await waitFor(cdp, `${path()}.endsWith("/app.html")`, "assistant page on the second sign-in");
  check("the second sign-in skips the notice", true);
  await appReady(cdp);
  await cdp.value(click("#logout-button"));
  await waitFor(cdp, `${path()}.endsWith("/login.html")`, "signed out");

  // 8. A user who has not acknowledged cannot open the assistant by typing its address (mock only:
  // the real check needs a second account without an acknowledgement; the server test covers it).
  if (!REAL_USER) {
    await signIn(cdp, "admin", "admin");
    await waitFor(cdp, `${path()}.endsWith("/notice.html")`, "notice page for the admin");
    await go(cdp, "app.html");
    await waitFor(cdp, `${path()}.endsWith("/notice.html")`, "redirect back to the notice");
    check("typing app.html before acknowledging leads back to the notice", true);
  }
}

async function main() {
  const profile = mkdtempSync(join(tmpdir(), "latentia-browser-"));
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
  console.log(`\n${results.length - failed}/${results.length} checks passed (${REAL_USER ? "real backend" : "mock"}, ${BASE})`);
  process.exitCode = failed > 0 ? 1 : 0;
}

main();
