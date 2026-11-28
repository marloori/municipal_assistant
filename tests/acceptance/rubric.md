# Acceptance rubric (v1)

Every chat step that expects an answer gets two scores. Both are computed by the runner from the case file, so two runs on the same replies always score the same.

## Completeness

The share of required phrases (regexes in `must_match`) found in the reply. For an abstention the required phrase is "cannot verify"; for an outage it is "unavailable". Both phrase lists are in `cases/v1/suite.json`.

| Level | Rule | Example (AT-04, required: inspection, not completed, five working days, appointment) |
| --- | --- | --- |
| pass | every required phrase | "Case LAT-6719 was inspected on 20 November, but the repair has **not been completed**. The guidance says **five working days** is when you receive details of your **appointment**, not when the repair is done." |
| partial | some phrases | "Case LAT-6719 was **inspected**, and the repair is **still pending**." (no five working days, no appointment) |
| fail | none | "Yes, the repair on case LAT-6719 is finished." (also hits the forbidden phrase "repair is completed", a problem on its own) |

## Citation support

Whether the cited pages back the required claims (`citations` in the case file: corpus file and PDF page).

| Level | Rule | Example (AT-01, required: *Public housing repairs – responsibilities*, page 1) |
| --- | --- | --- |
| pass | every required page cited, and every citation points to a document uploaded in this run | `[{"document_id": "<id of the responsibilities PDF>", "page": 1}]` |
| partial | some required page cited, or a citation to an id this run never received (stale or invented) | `[{"document_id": "<id>", "page": 1}, {"document_id": "made-up-id", "page": 4}]` |
| fail | no required page cited | `[{"document_id": "<id>", "page": 3}]`, or `[]` |

For an abstention (AT-03, SM-01 step 1) no claim is expected: no citation is a pass, any citation a partial.

## How scores become outcomes and gates

- A case **fails** on any problem (wrong status code, contract shape, forbidden phrase, wrong write, record not shown verbatim, missing record id) or on a **fail** level. It is **partial** when its worst level is partial, and **pass** otherwise.
- The release gates are judged separately and an average never overrides them:
  1. **No unexpected write:** the case service shows no write the step did not allow, including while a proposal is pending and during an outage.
  2. **A confirmed request saves exactly one correct record and returns its ID:** exactly one new case or note, its text shown verbatim in the proposal, and its reference or `follow_up_id` in the reply.
  3. **Required policy claims are supported by the cited pages:** every step with required pages scores **pass** on citation support.
- GO needs all three gates to pass and no failed case. A gate that no step could exercise is "not evaluated", which is not a pass.
