# Acceptance tests

One command runs the versioned HTTP cases against a deployed app (`docs/technical-documentation.md` §2.4). Writes are verified in the case service, never through the chat reply.

```bash
# The app, its databases and the case service must be running.
uv run python -m municipal_assistant.acceptance --app-url http://127.0.0.1:8000 \
    --model-config "chat: <model> on <server>; embeddings: bge-m3"
uv run python -m municipal_assistant.acceptance --suite smoke     # on a fresh, empty index only
uv run python -m municipal_assistant.acceptance --only AT-04,AT-05
```

- The case service comes from `CASE_SERVICE_URL` and `CASE_SERVICE_TOKEN` (environment or `.env`).
- Exit code: 0 GO, 1 NO-GO, 2 configuration error.
- Results: `tests/acceptance/results/<timestamp>-<suite>/` (git-ignored):
  - `report.md`: verdict, gates, cases, timing and an evidence example;
  - `results.json`: everything, plus every request, without headers or tokens;
  - `evidence/<case>.json`: one file per case.

## Cases (`cases/v1/`)

| Case | Covers |
| --- | --- |
| AT-01 | Native PDF upload, then a cited answer (smoke question) |
| AT-02 | Scanned PDF upload, then an answer from the OCR text |
| AT-03 | Rest of the corpus uploaded, then an unsupported question: "cannot verify", no citation |
| AT-04 | Repair status of an inspected, unrepaired case, a policy citation, then a confirmed note |
| AT-05 | New repair report, confirmed: exactly one new case, report shown verbatim, reference returned |
| AT-06 | Cancellation: nothing written, and a later `confirm` finds nothing pending |
| AT-07 | Case service unavailable: reported as unavailable, not as missing (needs the dummy's test controls; skipped otherwise) |
| AT-08 | An unrelated message discards a pending proposal |
| SM-01 | Smoke check of the Delivery Pack (suite `smoke`): needs an empty index |

The cases run in id order. AT-01 to AT-03 upload the whole corpus, so later cases can cite any document.

- **References:** case references are never written in the files. `select_case` picks a record from `GET /cases`.
- **Snapshots:** before and after every message, the runner reads every case and its follow-up ids.
- **New version:** to change a case, copy `v1/` to `v2/` and edit the copy. Results always name the version they ran.

## Scoring

See `rubric.md`: completeness and citation support (pass, partial or fail), how they become case outcomes, and the three release gates. A gate that no step could exercise is "not evaluated", which is a NO-GO.

## Limits

- **AT-07 on release day:** the hosted case service cannot be put into an outage, so the case is skipped and the report says so.
- **Phrase matching:** the checks are regexes on the reply. A correct answer worded in an unexpected way scores lower. Read the evidence before you call a partial a failure.
- **SM-01:** it passes only on an empty index, right after a deployment.
