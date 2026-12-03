// Tests for the mock backend. The write-safety cases mirror docs/technical-documentation.md §2.3:
// the real backend must pass the same scenarios. Run: node --test frontend/tests/
import assert from "node:assert/strict";
import { beforeEach, describe, it } from "node:test";

import { ApiError } from "../src/js/errors.js";
import { MOCK_NOTICE, createMockApi, createMockState, mockChatTurn } from "../src/js/mock.js";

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

function memoryStorage() {
  const values = new Map();
  return { getItem: (key) => values.get(key) ?? null, setItem: (key, value) => values.set(key, String(value)) };
}

/** Sign in and acknowledge the notice, as the notice page does. */
async function signIn(api, username, password) {
  const user = await api.login(username, password);
  await api.acknowledgeNotice(MOCK_NOTICE.version, MOCK_NOTICE.sha256);
  return user;
}

describe("mock API sessions and roles", () => {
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
    await signIn(api, "helpdesk", "helpdesk");
    assert.deepEqual(await api.me(), {
      username: "helpdesk",
      role: "helpdesk",
      notice: { version: "v1", acknowledged: true },
    });
  });

  it("refuses admin endpoints to help-desk staff with 403", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    await signIn(api, "helpdesk", "helpdesk");
    await assert.rejects(api.listUsers(), (error) => error.status === 403 && error.message !== "notice_required");
  });

  it("reports the simulated outage as 503, not 404", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    await signIn(api, "helpdesk", "helpdesk");
    await assert.rejects(api.getCase("HOU-0503"), (error) => error.status === 503);
    await assert.rejects(api.getCase("HOU-9999"), (error) => error.status === 404);
  });

  it("explains a letter for every role; only staff are warned about blocked content (D-048)", async () => {
    const letter = { name: "inject-test.pdf" };
    for (const [username, password, warned] of [["100001", "resident", false], ["helpdesk", "helpdesk", true]]) {
      const storage = memoryStorage();
      const api = createMockApi(storage, { latencyMs: 0, deps });
      await signIn(api, username, password);
      const result = await api.explainLetter(letter);
      assert.equal(Boolean(result.letter.warning), warned, username);
      assert.ok(result.reply.length > 0);
    }
  });

  it("keeps state across instances that share storage (page reloads)", async () => {
    const storage = memoryStorage();
    await createMockApi(storage, { latencyMs: 0, deps }).login("admin", "admin");
    assert.equal((await createMockApi(storage, { latencyMs: 0, deps }).me()).role, "admin");
  });

  it("lets an admin create a user who can then sign in", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    await signIn(api, "admin", "admin");
    await api.createUser({ username: "100002", password: "resident2", role: "citizen" });
    await assert.rejects(api.createUser({ username: "100002", password: "resident2", role: "citizen" }), (error) => {
      return error.status === 409;
    });
    await api.logout();
    assert.equal((await api.login("100002", "resident2")).role, "citizen");
  });
});

describe("mock API information notice", () => {
  const isNoticeRequired = (error) => error.status === 403 && error.message === "notice_required";

  it("reports the notice as not acknowledged at the first sign-in", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    const user = await api.login("helpdesk", "helpdesk");
    assert.deepEqual(user.notice, { version: "v1", acknowledged: false });
    assert.deepEqual(await api.getNotice(), { ...MOCK_NOTICE });
  });

  it("closes the UI-only endpoints until the notice is acknowledged", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    await api.login("admin", "admin");
    await assert.rejects(api.listDocuments(), isNoticeRequired);
    await assert.rejects(api.listUsers(), isNoticeRequired);
    await assert.rejects(api.getCase("HOU-1042"), isNoticeRequired);
    await api.acknowledgeNotice(MOCK_NOTICE.version, MOCK_NOTICE.sha256);
    assert.equal((await api.listDocuments()).length, 12);
    assert.equal((await api.me()).notice.acknowledged, true);
  });

  it("keeps the contract endpoints open without the acknowledgement", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    await api.login("helpdesk", "helpdesk");
    const reply = await api.sendChat("Who is responsible for the water supply?");
    assert.ok(reply.citations.length > 0);
    const upload = await api.uploadPolicy({ name: "New policy.pdf" });
    assert.equal(upload.status, "ready");
  });

  it("refuses an outdated notice with 409 and records nothing", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    await api.login("helpdesk", "helpdesk");
    await assert.rejects(api.acknowledgeNotice("v0", MOCK_NOTICE.sha256), (error) => error.status === 409);
    await assert.rejects(api.acknowledgeNotice("v1", "f".repeat(64)), (error) => error.message === "notice_outdated");
    assert.equal((await api.me()).notice.acknowledged, false);
  });

  it("asks for a session, and remembers the acknowledgement per user", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    await assert.rejects(api.acknowledgeNotice(MOCK_NOTICE.version, MOCK_NOTICE.sha256), (e) => e.status === 401);
    await signIn(api, "helpdesk", "helpdesk");
    await api.logout();
    assert.equal((await api.login("helpdesk", "helpdesk")).notice.acknowledged, true);
    await api.logout();
    assert.equal((await api.login("admin", "admin")).notice.acknowledged, false);
  });

  it("upgrades a mock state saved before the notice existed", async () => {
    const storage = memoryStorage();
    const { noticeAcks, ...oldState } = createMockState();
    storage.setItem("latentia.mock.v1", JSON.stringify(oldState));
    const api = createMockApi(storage, { latencyMs: 0, deps });
    assert.equal((await api.login("helpdesk", "helpdesk")).notice.acknowledged, false);
    assert.deepEqual(noticeAcks, {});
  });
});

describe("mock API withheld passages (D-043)", () => {
  const pdf = (name) => ({ name, type: "application/pdf", size: 1000 });

  it("withholds a passage from a 'dirty' upload and reports it to the uploader", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    await signIn(api, "helpdesk", "helpdesk");
    const clean = await api.uploadPolicy(pdf("clean-leaflet.pdf"));
    assert.equal(clean.withheld, 0);
    const dirty = await api.uploadPolicy(pdf("dirty-leaflet.pdf"));
    assert.equal(dirty.withheld, 1);
    const again = await api.uploadPolicy(pdf("dirty-leaflet.pdf"));
    assert.deepEqual([again.duplicate, again.withheld], [true, 1]);
    await assert.rejects(api.listWithheld(), (error) => error.status === 403);
  });

  it("lets the admin release or reject, with 409 for the same decision twice", async () => {
    const api = createMockApi(memoryStorage(), { latencyMs: 0, deps });
    await signIn(api, "admin", "admin");
    await api.uploadPolicy(pdf("dirty-leaflet.pdf"));
    const [passage] = await api.listWithheld();
    assert.equal(passage.state, "pending");
    const released = await api.releaseWithheld(passage.passage_id);
    assert.deepEqual([released.state, released.reviewed_by], ["released", "admin"]);
    assert.deepEqual(await api.listWithheld(), []);
    await assert.rejects(api.releaseWithheld(passage.passage_id), (error) => error.status === 409);
    assert.equal((await api.rejectWithheld(passage.passage_id)).state, "rejected");
    await assert.rejects(api.rejectWithheld("unknown"), (error) => error.status === 404);
    const actions = (await api.listAudit()).map((entry) => `${entry.action}:${entry.outcome}`);
    assert.deepEqual(actions.slice(0, 4), [
      "quarantine_reject:ok",
      "quarantine_release:denied:unchanged",
      "quarantine_release:ok",
      "quarantine:pending",
    ]);
  });
});
