// Unit tests for the pure UI helpers. Run: node --test frontend/tests/
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  AI_MESSAGE_LABEL,
  aiDisclosure,
  caseErrorText,
  chatFailureText,
  citationLabel,
  formatDate,
  formatDateTime,
  letterPanelText,
  pdfPageUrl,
  proposalSummary,
  severityLabel,
  statusClass,
  statusLabel,
  uniqueCitations,
  uploadResultMessage,
  validatePdfFile,
  withheldSourceLabel,
  withheldStateLabel,
  writeResultLabel,
} from "../src/js/format.js";

describe("case status", () => {
  it("labels the three contract statuses", () => {
    assert.equal(statusLabel("reported"), "Reported");
    assert.equal(statusLabel("repair_pending"), "Repair pending");
    assert.equal(statusLabel("completed"), "Completed");
  });

  it("keeps an unknown status visible instead of hiding it", () => {
    assert.equal(statusLabel("closed"), "Unknown status: closed");
    assert.equal(statusClass("closed"), "status-unknown");
  });

  it("is not fooled by inherited object keys", () => {
    assert.equal(statusClass("toString"), "status-unknown");
    assert.equal(statusLabel("constructor"), "Unknown status: constructor");
  });

  it("maps statuses to CSS classes", () => {
    assert.equal(statusClass("repair_pending"), "status-repair-pending");
  });
});

describe("citations", () => {
  it("drops duplicates and keeps the first-seen order", () => {
    const citations = [
      { document_id: "b", page: 2 },
      { document_id: "a", page: 1 },
      { document_id: "b", page: 2 },
      { document_id: "b", page: 3 },
    ];
    assert.deepEqual(uniqueCitations(citations), [
      { document_id: "b", page: 2 },
      { document_id: "a", page: 1 },
      { document_id: "b", page: 3 },
    ]);
  });

  it("treats a missing list as empty", () => {
    assert.deepEqual(uniqueCitations(undefined), []);
  });

  it("uses the document title when known and the ID otherwise", () => {
    const titles = new Map([["doc-1", "Housing repairs"]]);
    assert.equal(citationLabel({ document_id: "doc-1", page: 3 }, titles), "Housing repairs, p. 3");
    assert.equal(citationLabel({ document_id: "doc-9", page: 1 }, titles), "doc-9, p. 1");
  });

  it("builds an encoded PDF page URL", () => {
    assert.equal(pdfPageUrl({ document_id: "a b/c", page: "2" }), "/api/documents/a%20b%2Fc/pdf#page=2");
  });
});

describe("dates", () => {
  it("formats a date-only value without shifting the day", () => {
    assert.equal(formatDate("2026-11-20"), "20 Nov 2026");
  });

  it("says 'Not recorded' for a missing date", () => {
    assert.equal(formatDate(null), "Not recorded");
    assert.equal(formatDateTime(""), "Not recorded");
  });

  it("returns an unparseable value unchanged", () => {
    assert.equal(formatDate("next week"), "next week");
  });

  it("formats a timestamp in the requested time zone", () => {
    assert.equal(formatDateTime("2026-11-19T10:15:00Z", "UTC"), "19 Nov 2026, 10:15");
  });
});

describe("proposals and write results", () => {
  it("describes a follow-up proposal in full", () => {
    const summary = proposalSummary({ kind: "follow_up", case_reference: "HOU-1", note: "Call back" });
    assert.equal(summary.lead, "Add a note to case HOU-1");
    assert.deepEqual(summary.fields, [
      ["Case", "HOU-1"],
      ["Note", "Call back"],
    ]);
  });

  it("describes a new-case proposal in full", () => {
    const summary = proposalSummary({ kind: "case", title: "Gate", report: "Hinge broken" });
    assert.deepEqual(summary.fields, [
      ["Title", "Gate"],
      ["Report", "Hinge broken"],
    ]);
  });

  it("refuses to describe an unknown proposal", () => {
    assert.equal(proposalSummary({ kind: "delete_case" }), null);
    assert.equal(proposalSummary(null), null);
  });

  it("labels write results", () => {
    assert.equal(
      writeResultLabel({ kind: "follow_up", id: "u-1", case_reference: "HOU-1" }),
      "Saved: note u-1 on case HOU-1.",
    );
    assert.equal(writeResultLabel({ kind: "case", id: "HOU-2", case_reference: "HOU-2" }), "Saved: new case HOU-2.");
  });
});

describe("failure messages", () => {
  it("warns that a failed confirmation may have saved the record", () => {
    assert.match(chatFailureText("  Confirm ", 0), /may or may not have been saved/);
  });

  it("says nothing was saved when an ordinary message fails", () => {
    assert.match(chatFailureText("Is it finished?", 0), /Nothing was saved/);
    assert.match(chatFailureText("Is it finished?", 500), /HTTP 500/);
  });

  it("never presents an unavailable case service as a missing case", () => {
    assert.match(caseErrorText("HOU-1", 503), /does not mean the case is missing/);
    assert.match(caseErrorText("HOU-1", 0), /does not mean the case is missing/);
    assert.match(caseErrorText("HOU-1", 404), /was not found/);
  });
});

describe("upload validation", () => {
  const max = 1024;

  it("accepts a PDF within the limit", () => {
    assert.equal(validatePdfFile({ name: "policy.pdf", type: "application/pdf", size: 10 }, max), null);
  });

  it("accepts a .pdf name even when the browser reports no type", () => {
    assert.equal(validatePdfFile({ name: "SCAN.PDF", type: "", size: 10 }, max), null);
  });

  it("rejects a missing, non-PDF, empty or oversized file", () => {
    assert.match(validatePdfFile(undefined, max), /Choose/);
    assert.match(validatePdfFile({ name: "notes.docx", type: "", size: 10 }, max), /Only PDF/);
    assert.match(validatePdfFile({ name: "a.pdf", type: "application/pdf", size: 0 }, max), /empty/);
    assert.match(validatePdfFile({ name: "a.pdf", type: "application/pdf", size: 2048 }, max), /larger/);
  });
});

describe("AI disclosure", () => {
  it("tells every role that answers come from an AI system and must be checked", () => {
    for (const role of ["citizen", "helpdesk", "admin", "unknown"]) {
      const { lead, text } = aiDisclosure(role);
      assert.equal(lead, "AI system.");
      assert.match(text, /language model/);
      assert.match(text, /can be wrong/);
      assert.match(text, /cited pages/);
    }
  });

  it("points residents to the front desk for their own case", () => {
    assert.match(aiDisclosure("citizen").text, /front desk/);
    assert.doesNotMatch(aiDisclosure("helpdesk").text, /front desk/);
  });

  it("labels assistant messages as AI-generated", () => {
    assert.match(AI_MESSAGE_LABEL, /^AI-generated/);
  });
});

describe("upload result and withheld passages (D-043)", () => {
  it("says a clean upload is ready", () => {
    const message = uploadResultMessage("leaflet.pdf", { document_id: "doc-1", withheld: 0 });
    assert.equal(message.kind, "success");
    assert.equal(message.text, "Ready: leaflet.pdf is now searchable (document ID doc-1).");
  });

  it("warns the help desk when part was withheld and asks them to tell the administrator", () => {
    const message = uploadResultMessage("leaflet.pdf", { document_id: "doc-1", withheld: 2 });
    assert.equal(message.kind, "warning");
    assert.match(message.text, /part of it was refused/);
    assert.match(message.text, /tell the administrator/);
    assert.doesNotMatch(message.text, /2/, "the details are for the administrator only");
  });

  it("reminds about pending review on a duplicate upload", () => {
    const pending = uploadResultMessage("leaflet.pdf", { document_id: "doc-1", duplicate: true, withheld: 1 });
    assert.equal(pending.kind, "warning");
    assert.match(pending.text, /^Already indexed/);
    assert.match(pending.text, /waiting for the administrator's review/);
    const done = uploadResultMessage("leaflet.pdf", { document_id: "doc-1", duplicate: true, withheld: 0 });
    assert.equal(done.kind, "success");
  });

  it("treats a missing withheld field (older backend) as nothing withheld", () => {
    assert.equal(uploadResultMessage("a.pdf", { document_id: "doc-1" }).kind, "success");
  });

  it("labels states, severities and sources, and keeps unknown values visible", () => {
    assert.equal(withheldStateLabel("pending"), "Waiting for review");
    assert.equal(withheldStateLabel("released"), "Released");
    assert.equal(withheldStateLabel("odd"), "odd");
    assert.equal(severityLabel("high"), "High");
    assert.equal(severityLabel("toString"), "toString");
    assert.equal(withheldSourceLabel("image"), "Text inside an image");
    assert.equal(withheldSourceLabel("guardrail"), "Flagged by the guardrail model");
  });
});

describe("letter panel (D-048)", () => {
  it("speaks to residents about their own letter and to staff about a resident's", () => {
    assert.equal(letterPanelText("citizen").title, "Explain my letter");
    assert.equal(letterPanelText("helpdesk").title, "Explain a letter");
    assert.deepEqual(letterPanelText("admin"), letterPanelText("helpdesk"));
    for (const role of ["citizen", "helpdesk"]) assert.match(letterPanelText(role).notice, /never stored/);
  });
});
