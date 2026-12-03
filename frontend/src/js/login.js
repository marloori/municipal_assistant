/**
 * Sign-in page: sends the credentials, then opens the assistant page, or the
 * information notice first if the user has not acknowledged it (D-023).
 *
 * The role comes from the backend's stored account, never from this page.
 */
import { ApiError, api } from "./api.js";
import { USE_MOCK } from "./config.js";
import { el } from "./dom.js";
import { roleLabel } from "./format.js";
import { MOCK_USERS } from "./mock.js";
import { pageAfterSignIn } from "./notice-flow.js";
import { enhancePasswordFields } from "./password-reveal.js";

enhancePasswordFields();

const form = document.getElementById("login-form");
const usernameInput = document.getElementById("username");
const passwordInput = document.getElementById("password");
const errorBox = document.getElementById("login-error");
const submitButton = document.getElementById("login-button");
const mockHint = document.getElementById("mock-hint");

// Keep ?mock=... when moving to the next page.
const nextUrl = (user) => `${pageAfterSignIn(user)}${window.location.search}`;

function showError(text) {
  errorBox.textContent = text;
  errorBox.hidden = !text;
}

function renderMockHint() {
  if (!USE_MOCK) return;
  mockHint.append(
    el("p", {}, el("strong", {}, "Mock backend."), " Demo accounts, valid only in the mock:"),
    el(
      "ul",
      {},
      MOCK_USERS.map((user) => el("li", {}, `${roleLabel(user.role)}: ${user.username} / ${user.password}`)),
    ),
  );
  mockHint.hidden = false;
}

async function redirectIfSignedIn() {
  try {
    window.location.replace(nextUrl(await api.me()));
  } catch (error) {
    if (!(error instanceof ApiError && error.status === 401)) {
      showError(`The service is not reachable: ${error.message}`);
    }
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const username = usernameInput.value.trim();
  const password = passwordInput.value;
  if (!username || !password) {
    showError("Enter your username and password.");
    return;
  }
  showError("");
  submitButton.disabled = true;
  try {
    window.location.replace(nextUrl(await api.login(username, password)));
  } catch (error) {
    // One message for unknown user and wrong password, so the page does not reveal which accounts exist.
    const unauthorised = error instanceof ApiError && error.status === 401;
    showError(unauthorised ? "Username or password not recognised." : `Sign-in failed: ${error.message}`);
    passwordInput.value = "";
    passwordInput.focus();
  } finally {
    submitButton.disabled = false;
  }
});

// Ctrl+click (Cmd+click on a Mac) on Sign in shows a photo instead of signing in: the form is
// not submitted, so nothing is sent.
const teamDialog = document.getElementById("team-dialog");
submitButton.addEventListener("click", (event) => {
  if (!(event.ctrlKey || event.metaKey)) return;
  event.preventDefault();
  teamDialog.showModal();
});
document.getElementById("team-close").addEventListener("click", () => teamDialog.close());
teamDialog.addEventListener("click", (event) => {
  if (event.target === teamDialog) teamDialog.close(); // a click on the backdrop
});

renderMockHint();
redirectIfSignedIn();
