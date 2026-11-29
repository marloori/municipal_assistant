/**
 * Assistant page controller: wires the DOM to the API for every role.
 *
 * Showing or hiding panels by role is cosmetic. The backend checks the role on
 * every request; hiding a panel only keeps the screen relevant to the user.
 *
 * Users who have not acknowledged the information notice are sent to
 * notice.html first (D-023). While the chat is in use, a permanent line and a
 * label on every assistant message say that answers come from an AI system.
 */
import { ApiError, api } from "./api.js";
import { DEMO_ROLE, MAX_UPLOAD_BYTES, USE_MOCK } from "./config.js";
import { clear, el, openDialog } from "./dom.js";
import {
  AI_MESSAGE_LABEL,
  aiDisclosure,
  caseErrorText,
  chatFailureText,
  citationLabel,
  formatDate,
  formatDateTime,
  formatTime,
  pdfPageUrl,
  proposalSummary,
  roleLabel,
  statusClass,
  statusLabel,
  uniqueCitations,
  validatePdfFile,
  writeResultLabel,
} from "./format.js";
import { renderMarkdown } from "./markdown.js";
import { MOCK_USERS } from "./mock.js";
import { pageAfterSignIn, showNoticeText } from "./notice-flow.js";

const byId = (id) => document.getElementById(id);

// User guide per role. Admins use the help-desk guide until an admin section is written.
const MANUAL_BY_ROLE = Object.freeze({
  citizen: "manuals/citizen.md",
  helpdesk: "manuals/helpdesk.md",
  admin: "manuals/helpdesk.md",
});

const ui = {
  mockBadge: byId("mock-badge"),
  userName: byId("user-name"),
  userRole: byId("user-role"),
  logoutButton: byId("logout-button"),
  helpButton: byId("help-button"),
  helpDialog: byId("help-dialog"),
  helpClose: byId("help-close"),
  helpContent: byId("help-content"),
  viewSwitch: byId("view-switch"),
  viewAssistant: byId("view-assistant"),
  viewAdmin: byId("view-admin"),
  chatLog: byId("chat-log"),
  chatForm: byId("chat-form"),
  chatInput: byId("chat-input"),
  aiDisclosureText: byId("ai-disclosure-text"),
  noticeButton: byId("notice-button"),
  noticeDialog: byId("notice-dialog"),
  noticeClose: byId("notice-dialog-close"),
  noticeContent: byId("notice-dialog-content"),
  sendButton: byId("send-button"),
  newChatButton: byId("new-chat-button"),
  proposalCard: byId("proposal-card"),
  proposalLead: byId("proposal-lead"),
  proposalFields: byId("proposal-fields"),
  confirmButton: byId("confirm-button"),
  cancelButton: byId("cancel-button"),
  sourcesList: byId("sources-list"),
  sourcesEmpty: byId("sources-empty"),
  caseForm: byId("case-form"),
  caseInput: byId("case-input"),
  caseDetails: byId("case-details"),
  uploadForm: byId("upload-form"),
  uploadInput: byId("upload-input"),
  uploadButton: byId("upload-button"),
  uploadStatus: byId("upload-status"),
  documentsCount: byId("documents-count"),
  documentsList: byId("documents-list"),
  letterForm: byId("letter-form"),
  letterInput: byId("letter-input"),
  letterButton: byId("letter-button"),
  letterStatus: byId("letter-status"),
  userForm: byId("user-form"),
  userFormStatus: byId("user-form-status"),
  usersBody: byId("users-body"),
  auditBody: byId("audit-body"),
  auditRefresh: byId("audit-refresh"),
};

const state = {
  user: null,
  titlesById: new Map(),
  busy: false,
};

const isStaff = () => state.user?.role === "helpdesk" || state.user?.role === "admin";
const isAdmin = () => state.user?.role === "admin";

// ---------- Start-up ----------

async function main() {
  ui.mockBadge.hidden = !USE_MOCK;
  if (DEMO_ROLE) await signInForDemo(DEMO_ROLE);

  try {
    state.user = await api.me();
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      window.location.replace(`login.html${window.location.search}`);
      return;
    }
    appendNotice("error", `The assistant is not available: ${error.message}`);
    return;
  }
  // The server refuses the UI endpoints until then; this only shows the right page at once.
  if (pageAfterSignIn(state.user) !== "app.html") {
    window.location.replace(`notice.html${window.location.search}`);
    return;
  }

  renderUser();
  applyRole(state.user.role);
  bindEvents();
  resetCasePanel();
  appendNotice("info", welcomeText());

  // Independent loads run together; each reports its own failure in its panel.
  const loads = [refreshDocuments()];
  if (isAdmin()) loads.push(refreshUsers(), refreshAudit());
  await Promise.all(loads);
}

/** Mock only (?demo=role): sign in as the demo account of that role, to review a page quickly. */
async function signInForDemo(role) {
  const account = MOCK_USERS.find((user) => user.role === role);
  if (account) await api.login(account.username, account.password);
  // Drop ?demo from the address: otherwise a later sign-in as someone else would be overridden.
  const url = new URL(window.location.href);
  url.searchParams.delete("demo");
  window.history.replaceState(null, "", url);
}

function renderUser() {
  ui.userName.textContent = state.user.username;
  ui.userRole.textContent = roleLabel(state.user.role);
}

function applyRole(role) {
  for (const node of document.querySelectorAll("[data-roles]")) {
    node.hidden = !node.dataset.roles.split(/\s+/).includes(role);
  }
  ui.viewSwitch.hidden = role !== "admin";
  const disclosure = aiDisclosure(role);
  ui.aiDisclosureText.replaceChildren(el("strong", {}, disclosure.lead), ` ${disclosure.text}`);
  if (role === "citizen") {
    ui.chatInput.placeholder = "Ask about a council service. Enter to send, Shift+Enter for a new line.";
  }
}

function welcomeText() {
  if (state.user.role === "citizen") {
    return "Ask a question about council services. Answers come from the published policy documents, with sources.";
  }
  return "Describe the resident's enquiry. I check the case records and the indexed policies, and I say clearly what I cannot verify. Nothing is saved unless you confirm.";
}

function bindEvents() {
  ui.chatForm.addEventListener("submit", (event) => {
    event.preventDefault();
    submitChatInput();
  });
  ui.chatInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      submitChatInput();
    }
  });
  // The buttons send the same literal messages the acceptance tests send.
  ui.confirmButton.addEventListener("click", () => sendMessage("confirm"));
  ui.cancelButton.addEventListener("click", () => sendMessage("cancel"));
  ui.newChatButton.addEventListener("click", startNewChat);
  ui.logoutButton.addEventListener("click", logout);
  ui.helpButton.addEventListener("click", openHelp);
  ui.helpClose.addEventListener("click", () => ui.helpDialog.close());
  ui.noticeButton.addEventListener("click", openNotice);
  ui.noticeClose.addEventListener("click", () => ui.noticeDialog.close());
  // A click on the backdrop targets the dialog itself (its content fills the box): close.
  for (const dialog of [ui.helpDialog, ui.noticeDialog]) {
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
  }

  ui.caseForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const reference = ui.caseInput.value.trim();
    if (reference) loadCase(reference);
  });
  ui.uploadForm.addEventListener("submit", (event) => {
    event.preventDefault();
    uploadPolicy();
  });
  ui.letterForm.addEventListener("submit", (event) => {
    event.preventDefault();
    explainLetter();
  });
  ui.userForm.addEventListener("submit", (event) => {
    event.preventDefault();
    createUser();
  });
  ui.auditRefresh.addEventListener("click", refreshAudit);
  for (const tab of ui.viewSwitch.querySelectorAll("[data-view]")) {
    tab.addEventListener("click", () => showView(tab.dataset.view));
  }
}

// ---------- Chat ----------

function submitChatInput() {
  const text = ui.chatInput.value;
  if (!text.trim() || state.busy) return;
  ui.chatInput.value = "";
  sendMessage(text);
}

async function sendMessage(text) {
  const message = text.trim();
  if (!message || state.busy) return;
  setBusy(true);
  // The backend discards a pending proposal on any new message, so the card goes too.
  renderProposal(null);
  appendMessage("user", message);
  const typing = appendTyping();
  try {
    handleChatResponse(await api.sendChat(message));
  } catch (error) {
    const status = error instanceof ApiError ? error.status : 0;
    appendNotice("error", chatFailureText(message, status));
  } finally {
    typing.remove();
    setBusy(false);
  }
}

function handleChatResponse(chatResponse) {
  const citations = uniqueCitations(chatResponse.citations);
  appendMessage("assistant", chatResponse.reply ?? "", citations);
  renderSources(citations);
  if (chatResponse.write_result) appendNotice("success", writeResultLabel(chatResponse.write_result));
  renderProposal(chatResponse.proposal ?? null);
  if (chatResponse.case_reference && isStaff()) loadCase(chatResponse.case_reference);
}

function setBusy(busy) {
  state.busy = busy;
  ui.sendButton.disabled = busy;
  // Disabled while a request runs: a double click must not send "confirm" twice.
  ui.confirmButton.disabled = busy;
  ui.cancelButton.disabled = busy;
  ui.chatLog.setAttribute("aria-busy", String(busy));
}

function appendMessage(author, text, citations = []) {
  const isAssistant = author === "assistant";
  const item = el(
    "li",
    { className: `message message-${author}` },
    el(
      "p",
      { className: "message-meta" },
      `${isAssistant ? "Assistant" : "You"} · ${formatTime(new Date())}`,
      // Every model answer is marked as such (AI Act Art. 50; counters automation bias).
      isAssistant ? el("span", { className: "ai-label" }, AI_MESSAGE_LABEL) : null,
    ),
    el("p", { className: "message-text" }, text),
  );
  if (citations.length > 0) {
    const chips = citations.map((citation, index) => {
      const chip = el(
        "button",
        { type: "button", className: "citation-chip", title: "Show this source" },
        `[${index + 1}] ${citationLabel(citation, state.titlesById)}`,
      );
      // Re-show this message's sources: the panel may hold a later answer's citations.
      chip.addEventListener("click", () => {
        renderSources(citations);
        highlightSource(index);
      });
      return chip;
    });
    item.append(el("div", { className: "message-citations" }, chips));
  }
  ui.chatLog.append(item);
  scrollChatToEnd();
  return item;
}

function appendNotice(kind, text) {
  const item = el("li", { className: `chat-notice notice notice-${kind}` }, text);
  ui.chatLog.append(item);
  scrollChatToEnd();
  return item;
}

function appendTyping() {
  const item = el(
    "li",
    { className: "message message-assistant typing", "aria-label": "The assistant is working" },
    el("p", { className: "message-text" }, "Checking"),
  );
  ui.chatLog.append(item);
  scrollChatToEnd();
  return item;
}

function scrollChatToEnd() {
  ui.chatLog.scrollTop = ui.chatLog.scrollHeight;
}

function renderProposal(proposal) {
  clear(ui.proposalFields);
  if (!proposal) {
    ui.proposalCard.hidden = true;
    return;
  }
  const summary = proposalSummary(proposal);
  if (summary) {
    ui.proposalLead.textContent = summary.lead;
    for (const [label, value] of summary.fields) ui.proposalFields.append(el("dt", {}, label), el("dd", {}, value));
    ui.confirmButton.hidden = false;
  } else {
    // Never offer to confirm something this page cannot show in full.
    ui.proposalLead.textContent = "A proposal is waiting, but this page cannot display it. Cancel it and ask again.";
    ui.confirmButton.hidden = true;
  }
  ui.proposalCard.hidden = false;
  // The card shrinks the chat log: scroll again so the assistant's last message stays visible.
  scrollChatToEnd();
  // Focus stays in the message box on purpose: a stray Enter must never confirm a write.
}

async function startNewChat() {
  if (state.busy) return;
  try {
    await api.resetChat();
  } catch (error) {
    appendNotice("error", `Could not start a new chat: ${error.message}`);
    return;
  }
  // Clear everything, so the next resident never sees the previous one's case.
  clear(ui.chatLog);
  renderSources([]);
  renderProposal(null);
  resetCasePanel();
  appendNotice("info", welcomeText());
  ui.chatInput.focus();
}

// ---------- Sources ----------

function renderSources(citations) {
  clear(ui.sourcesList);
  ui.sourcesEmpty.hidden = citations.length > 0;
  citations.forEach((citation, index) => {
    const item = el(
      "li",
      { className: "source-item", id: `source-${index}` },
      el("span", { className: "source-index" }, `[${index + 1}]`),
      el("span", { className: "source-text" }, citationLabel(citation, state.titlesById)),
    );
    // The mock has no PDF files to open; the real backend serves them to staff.
    if (!USE_MOCK && isStaff()) {
      item.append(el("a", { className: "source-link", href: pdfPageUrl(citation), target: "_blank", rel: "noopener" }, "Open page"));
    }
    ui.sourcesList.append(item);
  });
}

function highlightSource(index) {
  const item = byId(`source-${index}`);
  if (!item) return;
  item.scrollIntoView({ block: "nearest", behavior: "smooth" });
  item.classList.add("is-highlighted");
  setTimeout(() => item.classList.remove("is-highlighted"), 1500);
}

// ---------- Case panel ----------

function resetCasePanel() {
  clear(ui.caseDetails);
  ui.caseDetails.append(
    el("p", { className: "muted" }, "A case consulted by the assistant, or looked up here, appears in this panel."),
  );
}

async function loadCase(reference) {
  clear(ui.caseDetails);
  ui.caseDetails.append(el("p", { className: "muted" }, `Loading case ${reference}...`));
  try {
    renderCase(await api.getCase(reference));
  } catch (error) {
    const status = error instanceof ApiError ? error.status : 0;
    const kind = status === 404 ? "warning" : "error";
    clear(ui.caseDetails);
    ui.caseDetails.append(el("p", { className: `notice notice-${kind}` }, caseErrorText(reference, status)));
  }
}

function renderCase(record) {
  const observations =
    record.observations.length > 0
      ? el("ul", { className: "timeline" }, record.observations.map((text) => el("li", {}, text)))
      : el("p", { className: "muted" }, "No visit or observation recorded.");

  const followUps =
    record.follow_ups.length > 0
      ? el(
          "ul",
          { className: "timeline" },
          record.follow_ups.map((followUp) =>
            el(
              "li",
              {},
              el(
                "span",
                { className: "timeline-meta" },
                `${formatDateTime(followUp.created_at)} · ${String(followUp.follow_up_id ?? "").slice(0, 8)}`,
              ),
              el("span", {}, followUp.note),
            ),
          ),
        )
      : el("p", { className: "muted" }, "No notes saved.");

  clear(ui.caseDetails);
  ui.caseDetails.append(
    el(
      "div",
      { className: "case-header" },
      el("span", { className: "case-ref" }, record.case_reference),
      el("span", { className: `status ${statusClass(record.status)}` }, statusLabel(record.status)),
    ),
    el("p", { className: "case-title" }, record.title),
    el(
      "dl",
      { className: "kv" },
      el("dt", {}, "Appointment"),
      el("dd", {}, formatDate(record.appointment_date)),
      el("dt", {}, "Report"),
      el("dd", {}, record.report),
    ),
    el("h3", { className: "subheading" }, "Observations"),
    observations,
    el("h3", { className: "subheading" }, "Notes"),
    followUps,
  );
}

// ---------- Documents ----------

function setStatus(node, kind, text) {
  node.textContent = text;
  node.className = `form-status form-status-${kind}`;
}

async function refreshDocuments() {
  try {
    const documents = await api.listDocuments();
    state.titlesById = new Map(documents.map((document) => [document.document_id, document.title]));
    ui.documentsCount.textContent = String(documents.length);
    clear(ui.documentsList);
    for (const document of documents) {
      ui.documentsList.append(
        el(
          "li",
          {},
          el("span", { className: "document-title" }, document.title),
          el("span", { className: "document-meta" }, `${document.pages} p. · ${document.document_id}`),
        ),
      );
    }
  } catch (error) {
    // Citations still work without titles: they fall back to the document ID.
    if (isStaff()) setStatus(ui.uploadStatus, "error", `Could not load the document list: ${error.message}`);
  }
}

async function uploadPolicy() {
  const file = ui.uploadInput.files?.[0];
  const problem = validatePdfFile(file, MAX_UPLOAD_BYTES);
  if (problem) {
    setStatus(ui.uploadStatus, "error", problem);
    return;
  }
  ui.uploadButton.disabled = true;
  setStatus(ui.uploadStatus, "info", `Indexing ${file.name}. Scanned documents can take a minute.`);
  try {
    const result = await api.uploadPolicy(file);
    await refreshDocuments();
    setStatus(ui.uploadStatus, "success", `Ready: ${file.name} is now searchable (document ID ${result.document_id}).`);
    ui.uploadForm.reset();
  } catch (error) {
    const status = error instanceof ApiError ? error.status : 0;
    const text =
      status === 0
        ? "No answer in time. The document may still be indexing: check the list before uploading it again."
        : `Upload refused: ${error.message}`;
    setStatus(ui.uploadStatus, "error", text);
  } finally {
    ui.uploadButton.disabled = false;
  }
}

async function explainLetter() {
  const file = ui.letterInput.files?.[0];
  const problem = validatePdfFile(file, MAX_UPLOAD_BYTES);
  if (problem) {
    setStatus(ui.letterStatus, "error", problem);
    return;
  }
  ui.letterButton.disabled = true;
  setStatus(ui.letterStatus, "info", `Reading ${file.name}...`);
  try {
    const result = await api.explainLetter(file);
    appendMessage("assistant", result.reply ?? "", uniqueCitations(result.citations));
    setStatus(ui.letterStatus, "success", "Done. The letter was not stored.");
    ui.letterForm.reset();
  } catch (error) {
    setStatus(ui.letterStatus, "error", `The letter could not be read: ${error.message}`);
  } finally {
    ui.letterButton.disabled = false;
  }
}

// ---------- User guide ----------

/**
 * Open the guide for the user's role. The file is fetched on every opening
 * (no cache), so edits to the Markdown show up without reloading the page.
 * It is a static file, not backend data, hence a plain fetch outside api.js.
 */
async function openHelp() {
  openDialog(ui.helpDialog);
  clear(ui.helpContent);
  ui.helpContent.append(el("p", { className: "muted" }, "Loading the guide..."));
  // Unknown roles get the resident guide, which reveals the least.
  const path = MANUAL_BY_ROLE[state.user?.role] ?? MANUAL_BY_ROLE.citizen;
  try {
    const httpResponse = await fetch(path, { cache: "no-store" });
    if (!httpResponse.ok) throw new Error(`HTTP ${httpResponse.status}`);
    const source = await httpResponse.text();
    clear(ui.helpContent);
    ui.helpContent.append(...renderMarkdown(source));
  } catch (error) {
    clear(ui.helpContent);
    ui.helpContent.append(el("p", { className: "notice notice-error" }, `The guide could not be loaded: ${error.message}`));
  }
}

// ---------- Information notice ----------

/** Reopen the full notice in force (the one the user acknowledged, or a newer one). */
async function openNotice() {
  openDialog(ui.noticeDialog);
  try {
    const notice = await api.getNotice();
    await showNoticeText(ui.noticeContent, notice.full_url);
  } catch (error) {
    clear(ui.noticeContent);
    ui.noticeContent.append(el("p", { className: "notice notice-error" }, `The notice could not be loaded: ${error.message}`));
  }
}

// ---------- Administration ----------

function showView(view) {
  ui.viewAssistant.hidden = view !== "assistant";
  ui.viewAdmin.hidden = view !== "admin";
  for (const tab of ui.viewSwitch.querySelectorAll("[data-view]")) {
    tab.setAttribute("aria-pressed", String(tab.dataset.view === view));
  }
  if (view === "admin") refreshAudit();
}

async function refreshUsers() {
  try {
    const users = await api.listUsers();
    clear(ui.usersBody);
    for (const user of users) {
      ui.usersBody.append(
        el(
          "tr",
          {},
          el("td", { className: "mono" }, user.username),
          el("td", {}, roleLabel(user.role)),
          el("td", {}, user.active ? "Yes" : "No"),
          el("td", {}, formatDateTime(user.created_at)),
        ),
      );
    }
  } catch (error) {
    setStatus(ui.userFormStatus, "error", `Could not load users: ${error.message}`);
  }
}

async function createUser() {
  const data = new FormData(ui.userForm);
  const user = {
    username: String(data.get("username") ?? "").trim(),
    password: String(data.get("password") ?? ""),
    role: String(data.get("role") ?? ""),
  };
  try {
    const created = await api.createUser(user);
    setStatus(ui.userFormStatus, "success", `User ${created.username} created as ${roleLabel(created.role)}.`);
    ui.userForm.reset();
    await Promise.all([refreshUsers(), refreshAudit()]);
  } catch (error) {
    setStatus(ui.userFormStatus, "error", error.message);
  }
}

async function refreshAudit() {
  try {
    const entries = await api.listAudit();
    clear(ui.auditBody);
    if (entries.length === 0) {
      ui.auditBody.append(el("tr", {}, el("td", { colspan: 6, className: "muted" }, "No activity recorded yet.")));
      return;
    }
    for (const entry of entries) {
      ui.auditBody.append(
        el(
          "tr",
          {},
          el("td", { className: "mono" }, formatDateTime(entry.ts)),
          el("td", { className: "mono" }, entry.actor),
          el("td", {}, entry.role === "-" ? "-" : roleLabel(entry.role)),
          el("td", {}, entry.action),
          el("td", { className: "mono" }, entry.target ?? ""),
          el("td", { className: entry.outcome === "ok" ? "" : `outcome-${entry.outcome}` }, entry.outcome),
        ),
      );
    }
  } catch (error) {
    clear(ui.auditBody);
    ui.auditBody.append(el("tr", {}, el("td", { colspan: 6 }, `Could not load the audit log: ${error.message}`)));
  }
}

async function logout() {
  try {
    await api.logout();
    window.location.replace(`login.html${window.location.search}`);
  } catch (error) {
    appendNotice("error", `Sign-out failed: ${error.message}. You are still signed in.`);
  }
}

main().catch((error) => {
  console.error(error);
  appendNotice("error", "Unexpected error. Reload the page; if it happens again, tell the administrator.");
});
