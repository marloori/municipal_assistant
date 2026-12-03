# Dummy case service

A development stand-in for the hosted Latentia case service. It implements the contract of the Delivery Pack (page 2; `docs/technical-documentation.md` §2.2) with synthetic records kept in memory, plus test controls to reset the data and simulate faults. On release day the app points `CASE_SERVICE_URL` and `CASE_SERVICE_TOKEN` at the hosted service instead; nothing else changes.

## Run

From the repository root:

```bash
uv run python -m dummy_cases                 # http://127.0.0.1:8001, docs at /docs
docker compose up -d dummy_cases             # same, in a container
```

Settings (environment or `.env`):

| Variable | Meaning |
| --- | --- |
| `CASE_SERVICE_TOKEN` | Required. The Bearer token clients must send. The same value the app uses. At least 16 characters; the placeholder `change-me` is refused. |
| `DUMMY_CASES_REFERENCE_START` | Optional. First case number after a reset. Unset: a random start every time, so code that hardcodes a reference fails early. |
| `DUMMY_CASES_TEST_CONTROLS` | Optional, default `true`. `false` removes the `/_test` endpoints. |

## Contract

Every endpoint except `/health` needs `Authorization: Bearer <token>`.

| Endpoint | Success | Errors |
| --- | --- | --- |
| `GET /health` | 200 `{"status": "ok"}`, no token needed, unaffected by simulated faults | |
| `GET /cases` | 200 `[{case_reference, title, status}]` | 401, 503 |
| `GET /cases/{ref}` | 200 summary plus `report`, `observations[]`, `appointment_date`, `follow_ups[]` | 401, 404, 503 |
| `POST /cases` `{title, report}` | 201 full case: new reference, `status=reported`, empty arrays, null date | 401, 422, 503 |
| `POST /cases/{ref}/follow-ups` `{note}` | 201 `{follow_up_id, case_reference, note, created_at}` | 401, 404, 422, 503 |

- Checks run in this order: token, simulated outage, body, reference. A body that is not valid JSON gets 422 before the token check.
- Lengths are measured after trimming (title 1–120, report 1–2000, note 1–1000), and the **trimmed** text is stored. Unknown fields and wrong types are 422.
- A note changes nothing else on the case. There are no edit or delete endpoints.
- Error bodies are `{"detail": ...}`. Clients must rely on the status code only: the hosted service's error bodies are not part of the contract.

## Seed data

Five synthetic housing-repair cases, reloaded by every reset:

| Title | Status | Why it is there |
| --- | --- | --- |
| No hot water in flat | `repair_pending` | Inspected, not repaired: the core scenario |
| Leaking kitchen tap | `repair_pending` | Inspected, appointment booked, **one saved note** |
| Cracked bedroom window pane | `repair_pending` | Appointment booked, not inspected yet |
| Damp patch on bathroom ceiling | `reported` | Nothing done yet |
| Broken front door lock | `completed` | Repair completed |

References look like `LAT-6719` and change after every reset unless pinned: discover them with `GET /cases`.

## Test controls

| Endpoint | Effect |
| --- | --- |
| `POST /_test/reset` | 204. Reloads the seed (new references unless pinned) and ends any fault. |
| `POST /_test/outage` | Sets the fault. Empty body = `{"mode": "unavailable"}`: every `/cases` endpoint answers 503 and nothing is read or written. |
| `POST /_test/outage` `{"mode": "slow", "delay_s": 15}` | Requests are processed, writes included, then the reply waits. A client with a shorter timeout sees a timed-out write that **was stored**: the case `docs/technical-documentation.md` §2.3 says to read back, never to retry. |
| `POST /_test/outage` `{"mode": "none"}` | Normal service. |

Both need the token.

## Image

```bash
docker buildx build --platform linux/arm64 -f dummy_cases/Dockerfile -t latentia-dummy-cases .
```

Built from the repository root, because the uv workspace and its lock file live there. It runs as a non-root user, has a `HEALTHCHECK` on `/health`, and contains no `.env`: the token comes from the environment at run time.

## Tests

`uv run pytest tests/unit/dummy_cases` covers the contract (401, 404, 422 with lengths after trimming, 503), the seed scenarios, reset, the slow-write mode and the settings.
