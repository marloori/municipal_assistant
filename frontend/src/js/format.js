/**
 * Pure formatting and validation helpers for the UI.
 *
 * Nothing here touches the DOM or the network, so every function can be
 * unit-tested with `node --test` (see frontend/tests/).
 */

const STATUS_LABELS = Object.freeze({
  reported: "Reported",
  repair_pending: "Repair pending",
  completed: "Completed",
});

const ROLE_LABELS = Object.freeze({
  citizen: "Resident",
  helpdesk: "Help desk",
  admin: "Administrator",
});

const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

/** Human-readable case status. Unknown values stay visible instead of being hidden. */
export function statusLabel(status) {
  return Object.hasOwn(STATUS_LABELS, status) ? STATUS_LABELS[status] : `Unknown status: ${status}`;
}

/** CSS modifier class for a case-status chip. */
export function statusClass(status) {
  return Object.hasOwn(STATUS_LABELS, status) ? `status-${status.replaceAll("_", "-")}` : "status-unknown";
}

/** Human-readable role name. */
export function roleLabel(role) {
  return Object.hasOwn(ROLE_LABELS, role) ? ROLE_LABELS[role] : String(role);
}

/**
 * Drop duplicate citations (same document and page), keeping first-seen order.
 * The backend may cite one page twice when two retrieved chunks come from it.
 */
export function uniqueCitations(citations) {
  const seen = new Set();
  const unique = [];
  for (const citation of citations ?? []) {
    const key = `${citation.document_id}#${citation.page}`;
    if (!seen.has(key)) {
      seen.add(key);
      unique.push(citation);
    }
  }
  return unique;
}

/** "Title, p. 3"; falls back to the raw document_id when the title is unknown. */
export function citationLabel(citation, titlesById) {
  const title = titlesById?.get(citation.document_id) ?? citation.document_id;
  return `${title}, p. ${citation.page}`;
}

/** Backend URL of a cited PDF page (see docs/ui-api.md). */
export function pdfPageUrl(citation) {
  return `/api/documents/${encodeURIComponent(citation.document_id)}/pdf#page=${Number(citation.page)}`;
}

/** "20 Nov 2026" from an ISO date or timestamp; "Not recorded" for null or empty. */
export function formatDate(value) {
  if (!value) return "Not recorded";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const options = { day: "numeric", month: "short", year: "numeric" };
  // A date-only string is parsed as UTC midnight: format it in UTC so the day cannot shift.
  if (DATE_ONLY.test(value)) options.timeZone = "UTC";
  return new Intl.DateTimeFormat("en-GB", options).format(date);
}

/** "19 Nov 2026, 10:15" from an ISO timestamp, in `timeZone` (default: the browser's). */
export function formatDateTime(value, timeZone = undefined) {
  if (!value) return "Not recorded";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    timeZone,
  }).format(date);
}

/** "14:05" for message timestamps. */
export function formatTime(date, timeZone = undefined) {
  return new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone }).format(date);
}

/**
 * Describe a pending write proposal for the confirmation card.
 *
 * Returns null for an unknown kind: the page must never offer to confirm a
 * proposal it cannot show in full.
 */
export function proposalSummary(proposal) {
  if (proposal?.kind === "follow_up") {
    return {
      lead: `Add a note to case ${proposal.case_reference}`,
      fields: [
        ["Case", proposal.case_reference],
        ["Note", proposal.note],
      ],
    };
  }
  if (proposal?.kind === "case") {
    return {
      lead: "Open a new repair case",
      fields: [
        ["Title", proposal.title],
        ["Report", proposal.report],
      ],
    };
  }
  return null;
}

/** Confirmation line shown after a confirmed write. */
export function writeResultLabel(result) {
  if (result?.kind === "follow_up") return `Saved: note ${result.id} on case ${result.case_reference}.`;
  if (result?.kind === "case") return `Saved: new case ${result.case_reference}.`;
  return "Saved.";
}

/**
 * Message shown when a chat request fails.
 *
 * Writes happen only on "confirm", so for any other message nothing was saved.
 * A failed "confirm" is ambiguous: the write may have happened before the
 * connection dropped, and nothing is ever retried automatically
 * (docs/technical-documentation.md §2.3).
 */
export function chatFailureText(sentMessage, status) {
  if (sentMessage.trim().toLowerCase() === "confirm") {
    return "The confirmation got no clear answer. The record may or may not have been saved: check the case panel before trying again.";
  }
  if (status === 0) return "The assistant did not answer in time or cannot be reached. Nothing was saved.";
  return `The assistant could not answer (HTTP ${status}). Nothing was saved.`;
}

/** Message for a failed case lookup. Unavailable is never presented as missing. */
export function caseErrorText(reference, status) {
  if (status === 404) return `Case ${reference} was not found in the case list. Check the reference with the resident.`;
  if (status === 503 || status === 0) {
    return "The case service is unavailable, so the record cannot be checked. This does not mean the case is missing.";
  }
  if (status === 403) return "Your role cannot view case records.";
  return `The case could not be loaded (HTTP ${status}).`;
}

/**
 * Check a file chosen for upload; returns an error message, or null when acceptable.
 *
 * Only a courtesy check for a quick message: the server validates the PDF
 * signature, size and page count itself.
 */
export function validatePdfFile(file, maxBytes) {
  if (!file) return "Choose a PDF file first.";
  const looksLikePdf = file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf");
  if (!looksLikePdf) return "Only PDF files are accepted.";
  if (file.size === 0) return "The file is empty.";
  if (file.size > maxBytes) return `The file is larger than ${Math.round(maxBytes / (1024 * 1024))} MB.`;
  return null;
}

// ---------- Withheld passages (D-043) ----------

const WITHHELD_STATE_LABELS = Object.freeze({
  pending: "Waiting for review",
  released: "Released",
  rejected: "Rejected",
});

const SEVERITY_LABELS = Object.freeze({ critical: "Critical", high: "High", medium: "Medium", info: "Info" });

const SOURCE_LABELS = Object.freeze({
  text_layer: "Text of the PDF",
  image: "Text inside an image",
  guardrail: "Flagged by the guardrail model",
});

/** Label of a withheld passage's review state. Unknown values stay visible. */
export function withheldStateLabel(state) {
  return Object.hasOwn(WITHHELD_STATE_LABELS, state) ? WITHHELD_STATE_LABELS[state] : String(state);
}

/** Label of a safety finding's severity. Unknown values stay visible. */
export function severityLabel(severity) {
  return Object.hasOwn(SEVERITY_LABELS, severity) ? SEVERITY_LABELS[severity] : String(severity);
}

/** Where the withheld text was found. Unknown values stay visible. */
export function withheldSourceLabel(source) {
  return Object.hasOwn(SOURCE_LABELS, source) ? SOURCE_LABELS[source] : String(source);
}

/**
 * The message after a policy upload. When passages were withheld, the help desk is told
 * that part of the document was not added, and to tell the administrator; the details are
 * for the administrator only (they review the passages in the Administration view).
 *
 * @param {string} fileName - The name of the uploaded file, for display.
 * @param {{document_id: string, duplicate?: boolean, withheld?: number}} result - The upload answer.
 * @returns {{kind: "success"|"warning", text: string}}
 */
export function uploadResultMessage(fileName, result) {
  const withheld = Number(result.withheld) || 0;
  const id = result.document_id;
  if (result.duplicate) {
    const base = `Already indexed: ${fileName} was uploaded before (document ID ${id}).`;
    if (withheld === 0) return { kind: "success", text: base };
    return {
      kind: "warning",
      text: `${base} Part of it is still withheld and waiting for the administrator's review.`,
    };
  }
  if (withheld === 0) return { kind: "success", text: `Ready: ${fileName} is now searchable (document ID ${id}).` };
  return {
    kind: "warning",
    text:
      `Indexed with part withheld: ${fileName} is searchable (document ID ${id}), but part of it was ` +
      "refused because it looked unsafe, and the assistant will not use that part. " +
      "Please tell the administrator, who will review it.",
  };
}

// ---------- AI disclosure (AI Act Art. 50, D-023) ----------

/** The label on every assistant message: it is machine-drafted and must be checked. */
export const AI_MESSAGE_LABEL = "AI-generated · check the cited pages";

/**
 * The permanent line above the message box: the user is talking to an AI system.
 *
 * @param {string} role - "citizen", "helpdesk" or "admin".
 * @returns {{lead: string, text: string}} `lead` is shown in bold.
 */
/**
 * Texts of the letter panel by role (D-048). Residents explain their own letter; staff
 * explain a letter a resident brought. In both cases the letter is never stored.
 */
export function letterPanelText(role) {
  if (role === "citizen") {
    return {
      title: "Explain my letter",
      notice: "Your letter is read in memory to answer you. It is never stored. After the explanation, ask your questions in the chat.",
      button: "Explain",
      request: "Please explain my letter.",
    };
  }
  return {
    title: "Explain a letter",
    notice: "A letter a resident brought, to understand it and decide what to reply. It is read in memory, never stored and never added to the policy index. Ask follow-up questions in the chat.",
    button: "Explain letter",
    request: "Please explain this letter.",
  };
}

export function aiDisclosure(role) {
  if (role === "citizen") {
    return {
      lead: "AI system.",
      text: "Answers are drafted by a language model from the published policies and can be wrong. Check the cited pages; for your own case, contact the front desk.",
    };
  }
  return {
    lead: "AI system.",
    text: "Answers are drafted by a language model from the indexed policies and the case records, and can be wrong. Check the cited pages before you rely on an answer.",
  };
}
