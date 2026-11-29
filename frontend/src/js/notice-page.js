/**
 * Information notice page (D-023): shown after sign-in until the user acknowledges the notice in force.
 *
 * The user reads the short notice, can open the full one, ticks the box and
 * continues. The page sends back the version and hash it showed, so the server
 * records exactly that text. The server enforces the rule; this page only
 * presents it.
 */
import { ApiError, api } from "./api.js";
import { openDialog } from "./dom.js";
import { canContinue, isNoticeOutdated, pageAfterSignIn, showNoticeText } from "./notice-flow.js";

const byId = (id) => document.getElementById(id);

const ui = {
  summary: byId("notice-summary"),
  fullButton: byId("notice-full-button"),
  form: byId("notice-form"),
  check: byId("notice-check"),
  error: byId("notice-error"),
  continueButton: byId("notice-continue"),
  user: byId("notice-user"),
  version: byId("notice-version"),
  logoutButton: byId("notice-logout"),
  dialog: byId("notice-dialog"),
  dialogClose: byId("notice-dialog-close"),
  dialogContent: byId("notice-dialog-content"),
};

const state = { notice: null, textShown: false, busy: false };

// Keep ?mock=... when moving to another page.
const pageUrl = (page) => `${page}${window.location.search}`;

function showError(text) {
  ui.error.textContent = text;
  ui.error.hidden = !text;
}

function refreshContinue() {
  ui.continueButton.disabled = !canContinue({ checked: ui.check.checked, ...state });
}

async function main() {
  bindEvents();
  refreshContinue();

  let user;
  try {
    user = await api.me();
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      window.location.replace(pageUrl("login.html"));
      return;
    }
    showError(`The service is not reachable: ${error.message}`);
    return;
  }
  if (pageAfterSignIn(user) === "app.html") {
    window.location.replace(pageUrl("app.html"));
    return;
  }
  ui.user.textContent = user.username;

  try {
    state.notice = await api.getNotice();
  } catch (error) {
    // Without the notice nobody can acknowledge it, and the assistant stays closed (fail closed).
    showError(`The information notice is unavailable, so the assistant cannot be used now: ${error.message}`);
    return;
  }
  ui.version.textContent = state.notice.version;
  state.textShown = await showNoticeText(ui.summary, state.notice.summary_url);
  refreshContinue();
}

function bindEvents() {
  ui.check.addEventListener("change", refreshContinue);
  ui.form.addEventListener("submit", (event) => {
    event.preventDefault();
    acknowledge();
  });
  ui.fullButton.addEventListener("click", openFullNotice);
  ui.dialogClose.addEventListener("click", () => ui.dialog.close());
  // A click on the backdrop targets the dialog itself: close.
  ui.dialog.addEventListener("click", (event) => {
    if (event.target === ui.dialog) ui.dialog.close();
  });
  ui.logoutButton.addEventListener("click", logout);
}

async function openFullNotice() {
  openDialog(ui.dialog);
  if (state.notice) {
    await showNoticeText(ui.dialogContent, state.notice.full_url);
  } else {
    ui.dialogContent.textContent = "The information notice is unavailable.";
  }
  ui.dialogClose.focus();
}

async function acknowledge() {
  if (!canContinue({ checked: ui.check.checked, ...state })) return;
  showError("");
  state.busy = true;
  refreshContinue();
  try {
    await api.acknowledgeNotice(state.notice.version, state.notice.sha256);
    window.location.replace(pageUrl("app.html"));
  } catch (error) {
    if (isNoticeOutdated(error)) {
      // A new version was published while this page was open: show the new text.
      showError("The notice has just been updated. Please read the new version.");
      ui.check.checked = false;
      state.textShown = false;
      state.notice = null;
      await reloadNotice();
    } else {
      showError(`Your acknowledgement could not be saved: ${error.message}`);
    }
  } finally {
    state.busy = false;
    refreshContinue();
  }
}

async function reloadNotice() {
  try {
    state.notice = await api.getNotice();
    ui.version.textContent = state.notice.version;
    state.textShown = await showNoticeText(ui.summary, state.notice.summary_url);
  } catch (error) {
    showError(`The information notice is unavailable: ${error.message}`);
  }
}

async function logout() {
  try {
    await api.logout();
    window.location.replace(pageUrl("login.html"));
  } catch (error) {
    showError(`Sign-out failed: ${error.message}. You are still signed in.`);
  }
}

main().catch((error) => {
  console.error(error);
  showError("Unexpected error. Reload the page; if it happens again, tell the administrator.");
});
