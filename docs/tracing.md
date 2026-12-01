# Tracing with Phoenix

Every part of the assistant that calls a model, the index or the case service can send OpenTelemetry spans to one Phoenix instance. The spans follow the OpenInference conventions, so Phoenix shows them as LLM, tool, retriever, embedding and chain spans. Tracing is off by default and costs nothing when off.

## Turning it on

Start Phoenix, then add the switch to whatever you run:

| What | Switch | Phoenix project |
| --- | --- | --- |
| The API (web chat, uploads) | `uv run municipal-assistant-serve --trace`, or `TRACE_ENABLED=true` with `uvicorn --factory municipal_assistant.api.app:create_app` | `PHOENIX_PROJECT_NAME` |
| The terminal chat | `uv run --project app municipal-assistant --trace` | `PHOENIX_PROJECT_NAME` |
| The acceptance runner | `uv run python -m municipal_assistant.acceptance --trace` | `PHOENIX_PROJECT_NAME` |
| The golden-set evaluation | `uv run --project app municipal-assistant-phoenix-eval run` | its experiment, plus `evaluators` |
| The agent and RAG evaluation | `uv run --project app municipal-assistant-agent-eval run` (docs/evaluation.md) | its experiment (the agent's spans per run), plus `evaluators` |

```bash
uv run --project app phoenix serve                  # UI and collector on http://localhost:6006
uv run municipal-assistant-serve --trace            # the API on 127.0.0.1:8000, traced
uv run python -m municipal_assistant.acceptance --trace   # optional: the cases, one trace each
```

In containers, use the optional Phoenix service and set the variable for the app:

```bash
docker compose --profile observability up -d phoenix
TRACE_ENABLED=true docker compose up -d app
```

### Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `TRACE_ENABLED` | `false` | The API traces. The command-line tools use `--trace` instead. |
| `PHOENIX_COLLECTOR_ENDPOINT` | `http://localhost:6006/v1/traces` | Where spans go (OTLP over HTTP). In compose: `CONTAINER_PHOENIX_COLLECTOR_ENDPOINT`, default `http://phoenix:6006/v1/traces`. |
| `PHOENIX_PROJECT_NAME` | `municipal-assistant` | One project for all live traffic: CLI, web, acceptance. |
| `TRACE_HIDE_PAYLOADS` | `false` | `true` keeps texts out of the spans; see Privacy. |

If tracing is on and Phoenix is not running, the app works normally. The exporter logs that it cannot send, and the spans are lost.

## What a trace looks like

### A web chat: one trace per chat

The web API serves one turn per request. Each chat (one `chat_id` cookie) still gets a single trace, with the same shape as a terminal conversation:

```
chat.conversation                      session.id, chat.role; child of the caller's traceparent, if any
├─ chat.turn #1                        message number, request.id, chat.path, chat.outcome, input and output
│  └─ agent.run                        role, tools offered, model calls, tools called, citations, budget
│     ├─ agent.tools_phase             red where a turn stopped (stopped:iterations, stopped:length, …)
│     │  ├─ ChatCompletion             LLM (automatic): messages, tools, tokens, latency
│     │  ├─ search_policies            TOOL: arguments, result, tool.outcome
│     │  │  └─ retrieval.search        RETRIEVER: query, mode, timings, passages (id, score, label, page, text)
│     │  │     └─ CreateEmbeddingResponse   EMBEDDING (automatic, vectors hidden)
│     │  ├─ ChatCompletion
│     │  └─ get_case                   TOOL: case.reference, case.status, tool.outcome
│     │     └─ case_service GET /cases/{case_reference}   status code, latency, error kind
│     └─ agent.answer_phase            answer status, cited ids, citations kept, adjustments
│        └─ ChatCompletion
├─ chat.turn #2                        a proposal: agent.run … propose_case (tool.outcome=proposed)
├─ chat.turn #3                        "confirm": chat.path=confirm
│  └─ chat.confirm                     decision, proposal kind, outcome, write kind and id
│     ├─ case_service GET /cases       the snapshot
│     ├─ case_service POST /cases      the write, once
│     └─ chat.confirm.read_back        only when the write's outcome was unknown
└─ chat.conversation.end               on "New chat": messages, turns ok and failed (red if any failed)
```

- The anchor `chat.conversation` is ended as soon as it starts, so each turn appears in Phoenix as soon as it finishes. This is the terminal chat's pattern (`chat/service.py`); the web version is `ConversationAnchors` in `tracing.py`.
- A chat is kept in memory like its history. After a restart, a chat continues in a new trace with the same `session.id`, and Phoenix's **Sessions** view still groups the turns.
- Every chat and upload response carries `X-Trace-Id`. With `X-Request-ID` and the `request.id` attribute, a trace and its audit records point to each other.

### The terminal chat

The same `chat.conversation` → `chat.turn` tree, with `chat.assemble_context` and `chat.summarize_history` under each turn (app/README.md, "Tracing").

### An upload

```
ingestion.document                     request.id, size, file name, document id, status, chunks, timings
├─ ingestion.extract                   audit status, pages by kind, OCR, findings, quarantined spans
├─ ingestion.chunk                     chunk count, size settings
├─ ingestion.embed                     texts; the embedding calls are its children
└─ ingestion.index                     points, dimensions
```

A refused file makes `ingestion.document` red. When an upload runs out of time, the stage where the deadline hit is red too.

### An acceptance run

```
acceptance.run                         suite, cases version, app URL
├─ acceptance.case AT-01               outcome, covers, problems as events (red when it fails)
│  ├─ ingestion.document …             the app's spans, when the app traces too
│  └─ chat.conversation …
├─ acceptance.case AT-02 …
└─ acceptance.run.end                  verdict, failed cases, gates as events
```

The runner sends a W3C `traceparent` header with each request. The app starts a new chat's anchor, or an upload, under that parent, so a case and everything the app did for it form one trace. The header only places spans; it grants nothing.

## Colours: what is red

| Span | Red when |
| --- | --- |
| `chat.turn`, `agent.run` | the outcome starts with `stopped:` or `error:`; for confirm turns, `unavailable`, `outcome_unknown`, `rejected`, `failed` or `not_configured` |
| `agent.tools_phase` / `agent.answer_phase` | the turn stopped in that phase (`error.kind` says why) |
| A tool | `not_allowed`, `invalid_arguments`, `unavailable`, `not_configured`, `failed`. `not_found`, `no_results` and `empty_index` are answers, not faults. |
| `retrieval.search` | the index or the embedding service did not answer |
| `case_service …` | any case-service error (`error.kind` = `case_service:unavailable`, `…:not_found`, …) |
| `ingestion.*` | the file was refused, or a stage raised |
| `chat.conversation.end`, `acceptance.run.end` | at least one turn failed / the verdict is NO-GO |

## Privacy

- **Never exported:** the case-service token (the client records neither headers nor bodies); the `chat_id` cookie, which is a capability (whoever holds it can confirm the chat's proposal), so the chat appears as `session.id = chat-<sha256 prefix>`; embedding vectors.
- **With `TRACE_HIDE_PAYLOADS=true`:** messages, replies, tool arguments and results (case records), LLM inputs and outputs, the uploader's file name and `user.id` are left out. Outcomes, counts, ids, case references, timings and token usage stay. Policy passages stay too, because they are public documents and a retrieval trace is useless without them.
- Phoenix listens on `127.0.0.1` only (compose binds it there). Traces can hold personal data when payloads are not hidden: keep Phoenix off networks that other people can reach.

## What is not traced

- `/health`: Docker probes it every few seconds, and its embedding check would flood Phoenix. It runs under `suppress_tracing()`.
- FastAPI's own request spans (FastAPI 0.165 adds them as soon as a tracer provider exists): they would make every request, static files included, a separate trace. The app turns them off (`telemetry=…` in `create_app`) and records `request.id` on its own spans instead.
- Sign-in, the information notice, the case panel's endpoint as a request (its case-service calls are traced), PostgreSQL and the audit log. They are not LLM, retrieval or agent work, and the audit log already records them.

## The frontend

The browser sends no spans. Every action in the GUI is an API request, so the server's spans already describe what the user did, grouped by chat. The `X-Trace-Id` header lets the GUI, or a person reading the network tab, open the turn's trace. A future dashboard can read the same data from Phoenix's REST API (spans, sessions, annotations).

Browser-side OpenTelemetry is left out on purpose. It needs a bundler (the frontend has no build step), and the collector would have to accept requests from browsers.

## Conventions for new spans

- Get the tracer with `tracing.get_tracer()`, and set the OpenInference kind with `set_kind` or `set_chain_kind`.
- Name spans `<area>.<step>` (`chat.turn`, `agent.run`, `ingestion.embed`); tools use their tool name.
- Put texts that may hold personal data through `set_payload`, which respects `TRACE_HIDE_PAYLOADS`. Use `set_attributes` for everything else (it skips `None`).
- A handled failure is `mark_failed(span, kind)`; an exception you catch is `record_error(span, exc, kind)`.
- Test spans with an in-memory exporter (`tests/unit/agent/test_tracing.py`).
