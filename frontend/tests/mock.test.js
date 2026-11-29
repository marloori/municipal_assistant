// Tests for the mock backend. The write-safety cases mirror CLAUDE.md §2.3:
// the real backend must pass the same scenarios. Run: node --test frontend/tests/
import assert from "node:assert/strict";
import { beforeEach, describe, it } from "node:test";

import { ApiError } from "../src/js/errors.js";
import { createMockApi, createMockState, mockChatTurn } from "../src/js/mock.js";

const FIXED_ID = "00000000-0000-4000-8000-000000000001";
const deps = { newId: () => FIXED_ID, now: () => new Date("2026-11-26T09:00:00Z") };

const noteCount = (state) => state.cases.reduce((total, record) => total + record.follow_ups.length, 0);

describe("write safety", () => {
  let state;
  beforeEach(() => {
    state = createMockState();
  });

  it("saves nothing on 'confirm' when no proposal is pending", () => {
    const before = noteCount(state);
    const result = mockChatTurn(state, "confirm", "helpdesk", deps);
    assert.equal(result.write_result, null);
    assert.equal(noteCount(state), before);
  });

  it("only proposes a note, then saves exactly one on 'confirm'", () => {
    const before = noteCount(state);
    const proposed = mockChatTurn(state, "Leave a note on HOU-1042 for the repairs team", "helpdesk", deps);
    assert.equal(proposed.proposal.kind, "follow_up");
    assert.equal(proposed.proposal.case_reference, "HOU-1042");
    assert.equal(noteCount(state), before, "a proposal must not write");

    const confirmed = mockChatTurn(state, "confirm", "helpdesk", deps);
    assert.equal(noteCount(state), before + 1);
    assert.deepEqual(confirmed.write_result, { kind: "follow_up", id: FIXED_ID, case_reference: "HOU-1042" });
  });

  it("saves nothing after 'cancel', and a later 'confirm' finds nothing", () => {
    const before = noteCount(state);
    mockChatTurn(state, "Leave a note on HOU-1042", "helpdesk", deps);
    const cancelled = mockChatTurn(state, "cancel", "helpdesk", deps);
    assert.match(cancelled.reply, /Nothing was saved/);
    mockChatTurn(state, "confirm", "helpdesk", deps);
    assert.equal(noteCount(state), before);
  });

  it("discards a pending proposal when any other message arrives", () => {
    const before = noteCount(state);
    mockChatTurn(state, "Leave a note on HOU-1042", "helpdesk", deps);
    const other = mockChatTurn(state, "Who is responsible for the water supply?", "helpdesk", deps);
    assert.match(other.reply, /discarded and nothing was saved/);
    mockChatTurn(state, "confirm", "helpdesk", deps);
    assert.equal(noteCount(state), before);
  });

  it("opens exactly one case with the contract defaults on 'confirm'", () => {
    const casesBefore = state.cases.length;
    const proposed = mockChatTurn(state, "Open a new case: the garden gate hinge is broken", "helpdesk", deps);
    assert.equal(proposed.proposal.kind, "case");
    assert.equal(state.cases.length, casesBefore);

    const confirmed = mockChatTurn(state, "confirm", "helpdesk", deps);
    assert.equal(state.cases.length, casesBefore + 1);
    const created = state.cases.at(-1);
    assert.equal(confirmed.write_result.case_reference, created.case_reference);
    assert.equal(created.status, "reported");
    assert.deepEqual(created.observations, []);
    assert.deepEqual(created.follow_ups, []);
    assert.equal(created.appointment_date, null);
  });

  it("accepts 'confirm' regardless of case and surrounding spaces", () => {
    mockChatTurn(state, "Leave a note on HOU-1042", "helpdesk", deps);
    const confirmed = mockChatTurn(state, "  Confirm ", "helpdesk", deps);
    assert.notEqual(confirmed.write_result, null);
  });
});

describe("answers", () => {
  let state;
  beforeEach(() => {
    state = createMockState();
  });

  it("does not present an inspection as a completed repair", () => {
    const result = mockChatTurn(state, "Is the repair on HOU-1042 finished?", "helpdesk", deps);
    assert.match(result.reply, /cannot confirm that the work is finished/);
    assert.equal(result.case_reference, "HOU-1042");
    assert.ok(result.citations.length > 0);
  });

  it("says it cannot verify an unsupported question, with no citations", () => {
    const result = mockChatTurn(state, "What is the mayor's favourite colour?", "helpdesk", deps);
    assert.match(result.reply, /cannot verify/);
    assert.deepEqual(result.citations, []);
  });

  it("keeps an unavailable service distinct from a missing case", () => {
    const result = mockChatTurn(state, "The case service had an outage, check again", "helpdesk", deps);
    assert.match(result.reply, /does not mean the case is missing/);
  });

  it("gives residents no case lookups and no proposals", () => {
    const lookup = mockChatTurn(state, "Is the repair on HOU-1042 finished?", "citizen", deps);
    assert.equal(lookup.case_reference, null);
    const note = mockChatTurn(state, "Leave a note on HOU-1042", "citizen", deps);
    assert.equal(note.proposal, null);
    assert.equal(state.chat.pending, null);
  });
});

describe("mock API sessions and roles", () => {
  function memoryStorage() {
    const values = new Map();
    return { getItem: (key) => values.get(key) ?? null, setItem: (key, value) => values.set(key, String(value)) };
  }

  it("rejects a wrong password with 401 and the generic message", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    await assert.rejects(api.login("helpdesk", "wrong"), (error) => {
      assert.ok(error instanceof ApiError);
      assert.equal(error.status, 401);
      assert.equal(error.message, "Username or password not recognised.");
      return true;
    });
  });

  it("returns the stored role after sign-in", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    await api.login("helpdesk", "helpdesk");
    assert.deepEqual(await api.me(), { username: "helpdesk", role: "helpdesk" });
  });

  it("refuses admin endpoints to help-desk staff with 403", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    await api.login("helpdesk", "helpdesk");
    await assert.rejects(api.listUsers(), (error) => error.status === 403);
  });

  it("reports the simulated outage as 503, not 404", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    await api.login("helpdesk", "helpdesk");
    await assert.rejects(api.getCase("HOU-0503"), (error) => error.status === 503);
    await assert.rejects(api.getCase("HOU-9999"), (error) => error.status === 404);
  });

  it("keeps state across instances that share storage (page reloads)", async () => {
    const storage = memoryStorage();
    await createMockApi(storage, { latencyMs: 0, deps }).login("admin", "admin");
    assert.equal((await createMockApi(storage, { latencyMs: 0, deps }).me()).role, "admin");
  });

  it("lets an admin create a user who can then sign in", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    await api.login("admin", "admin");
    await api.createUser({ username: "100002", password: "resident2", role: "citizen" });
    await assert.rejects(api.createUser({ username: "100002", password: "resident2", role: "citizen" }), (error) => {
      return error.status === 409;
    });
    await api.logout();
    assert.equal((await api.login("100002", "resident2")).role, "citizen");
  });
});
