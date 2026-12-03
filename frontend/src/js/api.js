/**
 * Single entry point for every backend call.
 *
 * Exposes the same methods whether the mock or the real backend is active, so
 * the pages never know which one answers. Endpoints: docs/ui-api.md.
 *
 * No request is ever retried automatically: a retried "confirm" could save a
 * record twice (docs/technical-documentation.md §2.3).
 *
 * A "notice_required" answer (a new information notice was published while the
 * user was signed in) sends the user to the notice page (notice-flow.js).
 */
import { CHAT_TIMEOUT_MS, DEFAULT_TIMEOUT_MS, LETTER_TIMEOUT_MS, UPLOAD_TIMEOUT_MS, USE_MOCK } from "./config.js";
import { ApiError } from "./errors.js";
import { createMockApi } from "./mock.js";
import { guardNotice } from "./notice-flow.js";

/**
 * Send one same-origin request and decode the JSON answer.
 *
 * @throws {ApiError} status 0 on timeout or network failure, else the HTTP status.
 */
async function request(path, { method = "GET", json, formData, timeoutMs = DEFAULT_TIMEOUT_MS } = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const init = { method, credentials: "same-origin", signal: controller.signal, headers: { Accept: "application/json" } };
  if (json !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(json);
  } else if (formData) {
    init.body = formData; // the browser sets the multipart boundary itself
  }

  let httpResponse;
  try {
    httpResponse = await fetch(path, init);
  } catch (error) {
    const timedOut = error.name === "AbortError";
    throw new ApiError(0, timedOut ? "The server did not answer in time." : "The server cannot be reached.");
  } finally {
    clearTimeout(timer);
  }

  if (!httpResponse.ok) throw new ApiError(httpResponse.status, await errorDetail(httpResponse));
  return httpResponse.status === 204 ? null : httpResponse.json();
}

/** Extract FastAPI's `detail` message, or a generic one when the body is not usable. */
async function errorDetail(httpResponse) {
  try {
    const body = await httpResponse.json();
    if (typeof body?.detail === "string") return body.detail;
  } catch {
    // Not JSON (e.g. a proxy error page): fall through to the generic message.
  }
  return `Request failed (HTTP ${httpResponse.status}).`;
}

function uploadForm(file) {
  const form = new FormData();
  form.append("file", file);
  return form;
}

function createHttpApi() {
  return {
    login: (username, password) => request("/api/auth/login", { method: "POST", json: { username, password } }),
    logout: () => request("/api/auth/logout", { method: "POST" }),
    me: () => request("/api/auth/me"),
    getNotice: () => request("/api/notice"),
    acknowledgeNotice: (version, sha256) =>
      request("/api/notice/acknowledge", { method: "POST", json: { version, sha256 } }),
    sendChat: (message) => request("/chat", { method: "POST", json: { message }, timeoutMs: CHAT_TIMEOUT_MS }),
    resetChat: () => request("/api/chat/reset", { method: "POST" }),
    listDocuments: () => request("/api/documents"),
    uploadPolicy: (file) =>
      request("/documents", { method: "POST", formData: uploadForm(file), timeoutMs: UPLOAD_TIMEOUT_MS }),
    getCase: (reference) => request(`/api/cases/${encodeURIComponent(reference)}`),
    explainLetter: (file) =>
      request("/api/letters/explain", { method: "POST", formData: uploadForm(file), timeoutMs: LETTER_TIMEOUT_MS }),
    listUsers: () => request("/api/admin/users"),
    createUser: (user) => request("/api/admin/users", { method: "POST", json: user }),
    listAudit: () => request("/api/admin/audit?limit=100"),
    // Withheld passages (D-043): state is "pending", "released", "rejected" or "all".
    listWithheld: (state = "pending") => request(`/api/admin/quarantine?state=${encodeURIComponent(state)}`),
    releaseWithheld: (passageId) =>
      request(`/api/admin/quarantine/${encodeURIComponent(passageId)}/release`, { method: "POST" }),
    rejectWithheld: (passageId) =>
      request(`/api/admin/quarantine/${encodeURIComponent(passageId)}/reject`, { method: "POST" }),
  };
}

function sessionStorageOrNull() {
  try {
    return window.sessionStorage;
  } catch {
    return null; // storage blocked: the mock keeps its state for this page only
  }
}

function goToNotice() {
  if (!window.location.pathname.endsWith("/notice.html")) {
    window.location.replace(`notice.html${window.location.search}`);
  }
}

export const api = guardNotice(USE_MOCK ? createMockApi(sessionStorageOrNull()) : createHttpApi(), goToNotice);
export { ApiError };
