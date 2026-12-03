// Tests for the notice helpers (D-023). Run: node --test frontend/tests/
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { ApiError } from "../src/js/errors.js";
import { canContinue, guardNotice, isNoticeOutdated, isNoticeRequired, pageAfterSignIn } from "../src/js/notice-flow.js";

describe("pageAfterSignIn", () => {
  it("opens the assistant only after the acknowledgement", () => {
    assert.equal(pageAfterSignIn({ notice: { version: "v1", acknowledged: true } }), "app.html");
    assert.equal(pageAfterSignIn({ notice: { version: "v1", acknowledged: false } }), "notice.html");
  });

  it("sends the user to the notice page when the state is missing or odd", () => {
    for (const user of [{}, { notice: null }, { notice: { acknowledged: "yes" } }, null, undefined]) {
      assert.equal(pageAfterSignIn(user), "notice.html");
    }
  });
});

describe("canContinue", () => {
  it("needs the ticked box and the text on screen", () => {
    assert.equal(canContinue({ checked: false, textShown: true, busy: false }), false);
    assert.equal(canContinue({ checked: true, textShown: false, busy: false }), false);
    assert.equal(canContinue({ checked: true, textShown: true, busy: false }), true);
  });

  it("stays disabled while the acknowledgement is being sent", () => {
    assert.equal(canContinue({ checked: true, textShown: true, busy: true }), false);
  });
});

describe("notice errors", () => {
  it("recognises only the exact server answers", () => {
    assert.ok(isNoticeRequired(new ApiError(403, "notice_required")));
    assert.ok(!isNoticeRequired(new ApiError(403, "Not allowed for your role.")));
    assert.ok(!isNoticeRequired(new Error("notice_required")));
    assert.ok(isNoticeOutdated(new ApiError(409, "notice_outdated")));
    assert.ok(!isNoticeOutdated(new ApiError(409, "A user with this username already exists.")));
  });
});

describe("guardNotice", () => {
  it("calls the handler on notice_required and still throws the error", async () => {
    let calls = 0;
    const api = guardNotice(
      {
        listUsers: async () => {
          throw new ApiError(403, "notice_required");
        },
      },
      () => {
        calls += 1;
      },
    );
    await assert.rejects(api.listUsers(), (error) => error.status === 403);
    assert.equal(calls, 1);
  });

  it("passes results and other errors through untouched", async () => {
    let calls = 0;
    const api = guardNotice(
      {
        me: async (value) => ({ username: value }),
        getCase: async () => {
          throw new ApiError(404, "Case HOU-9 was not found.");
        },
      },
      () => {
        calls += 1;
      },
    );
    assert.deepEqual(await api.me("helpdesk"), { username: "helpdesk" });
    await assert.rejects(api.getCase(), (error) => error.status === 404);
    assert.equal(calls, 0);
  });
});
