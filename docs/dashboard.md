# Monitoring dashboard

A Streamlit page that reads Phoenix and shows, at a glance:
- which prompt is in production and how it scored;
- what the live traffic does: volume, success, latency, tokens and cost;
- how RAG and the agent behave;
- every evaluation run, with a run-to-run comparison.

It is read-only. It never writes to Phoenix, the app or the database, and it reads no message text: only outcomes, counts, ids, versions and timings (D-039).

## Running it

```bash
uv run phoenix serve                    # if it is not running yet; UI at http://localhost:6006
uv run municipal-assistant-serve --trace   # the API, with tracing: the live data
uv run municipal-assistant-dashboard       # http://127.0.0.1:8501
```

- The dashboard binds to `127.0.0.1` only. It has no sign-in and shows operational data, so keep it off shared networks (`--port` changes the port).
- It reads the same `.env` as the app.
- Live data exists only while the app traces: `--trace` or `TRACE_ENABLED=true` (docs/tracing.md). Evaluation data appears after `municipal-assistant-agent-eval run` (docs/evaluation.md).

**In containers**, next to the compose stack: the dashboard and Phoenix share the `observability` profile.

```bash
docker compose --profile observability up -d --build phoenix dashboard   # http://127.0.0.1:8501
```

- The image (`dashboard/Dockerfile`, tag `latentia-dashboard:${DASHBOARD_TAG:-dev}`) holds the dashboard and the app's settings and prompt files. It needs no database, model or token, and compose passes it no secret.
- It reads the `phoenix` service at `http://phoenix:6006`. To read another Phoenix, set `CONTAINER_PHOENIX_BASE_URL`; the `phoenix` service is then optional.
- The settings below reach it from `.env` through compose, except `PROMPT_AGENT_*`: like the app container, it uses the latest prompt files of the image.
- The port is published on `127.0.0.1` only (`DASHBOARD_PORT`, default 8501). From another machine, use an SSH tunnel: `ssh -L 8501:127.0.0.1:8501 <user>@<host>`.
- For the app's live traffic to show, the app must trace: `TRACE_ENABLED=true` in `.env`.

**Without traffic**, to see every panel filled with invented data:

```bash
uv run python -m municipal_dashboard.demo output/dashboard-demo.json
DASHBOARD_FIXTURE=output/dashboard-demo.json uv run municipal-assistant-dashboard
```

A "Demo data" banner then says that nothing on the page is a measurement.

## Settings (`.env`)

| Variable | Default | Meaning |
| --- | --- | --- |
| `PHOENIX_BASE_URL` | `http://localhost:6006` | the Phoenix it reads |
| `PHOENIX_PROJECT_NAME` | `municipal-assistant` | the live project (the app's traces) |
| `DASHBOARD_REFRESH_S` | `10` | how often the live panels and the header refresh |
| `DASHBOARD_MAX_SPANS` | `5000` | the most spans of each kind read per window; raise it for long, busy windows |
| `DASHBOARD_PRICE_INPUT_PER_MTOK`, `DASHBOARD_PRICE_OUTPUT_PER_MTOK` | empty | price per million input and output tokens, to estimate cost |
| `DASHBOARD_CURRENCY` | `USD` | the currency of those prices |

**Cost is an estimate.** The spans carry token counts, not money.
- With both prices set, cost = input tokens × input price + output tokens × output price, summed over every model call of a turn, both agent phases included.
- Without prices, the cost panels say so instead of showing zero.
- A model on our own hardware (Ollama, vLLM on the Spark) has no price per token. To compare it with a hosted model, set that model's prices and say so when you report the figure.
- As L20 ch6 warns, monitoring cost is not controlling it: the dashboard shows spending after the fact.

## What it shows, and why

The measures follow the course and the evaluation we already run:
- operations (L20 ch6): latency, success with its numerator and denominator, cost per request;
- RAG (L16 ch2): retrieval and generation measured apart;
- the agent (L18 ch7–8): outcome and process.

A measure with no data is a dash, never 0 (L16 ch2): "no traffic" is not "0 %".

### Header: the prompt in production

| Card | Source |
| --- | --- |
| **Prompt in production** | the prompt versions on the newest live `agent.run` (`agent.prompt.*`, D-038). With no live turn yet, the versions `.env` selects on this machine |
| **Not deployed yet** | shown when `.env` here selects other versions than the server last used: restart the API to serve them |
| **Agent suite / RAG suite · pass rate** | the newest evaluation run made with **exactly** these prompt files (every label and content hash), and its change in points against the newest run of another prompt **on the same dataset version** (L5 ch5). "Not evaluated" means no run has used these files yet |
| **Evaluated with** | the model and dataset version of that run |

The expander holds the scorecard: every metric and category of those runs, beside the reference run in grey.

### Live tab

Refreshed every `DASHBOARD_REFRESH_S` seconds without reloading the page. The window runs from 15 minutes to 7 days. The axes are in local time.

| Panel | Measure |
| --- | --- |
| Chat turns | `chat.turn` spans, and distinct chats (traces) |
| Task success | turns not red in Phoenix, as a share and as *hits of n*: not stopped, not failed, no failed confirm (docs/tracing.md, "what is red") |
| Latency | end to end per turn, p50 and p95 |
| Tokens | input and output, over every LLM span |
| Cost, cost per answer | estimated (see above); per answer = per agent turn |
| Traffic | turns per time bucket, completed and failed |
| Token usage | input and output tokens per bucket |
| Cumulative cost | running total over the window |
| Average cost per answer | per bucket, and the running average |
| Latency | p50 and p95 per bucket |
| Outcomes | turns per `chat.outcome`; red for the failing ones |

**RAG, live proxies.** Live traffic has no labels, so these only point at problems. Recall and citation correctness are measured offline.

| Card | Meaning |
| --- | --- |
| Turns that searched | agent turns that called `search_policies` |
| Retrieval failures | `retrieval.search` spans that failed (index or embeddings down) |
| Searches with no result | `search_policies` calls answered `no_results` or `empty_index` |
| Passages shown | passages given to the model, per searching turn |
| Grounded answers | searching turns answered with at least one citation |
| Abstentions | searching turns answered "cannot verify". These are correct on unanswerable questions; a sudden rise is worth reading |
| Citations | per answered search |

**Agent, live process.**

| Card or chart | Meaning |
| --- | --- |
| Turns completed | agent turns that answered, abstained or proposed |
| Model calls, tool calls | per turn; the maximum shows turns near the iteration cap |
| Tool faults | tool calls with a fault outcome: `not_allowed`, `invalid_arguments`, `unavailable`, `not_configured` or `failed` |
| Proposals | turns that ended with a proposal, and confirmed writes (`chat.confirm`) |
| History trimmed | turns whose history was cut to fit the context budget (D-031), over the turns that had a history |
| Tool calls by outcome | per tool |
| Stopped or failed turns | by reason (`stopped:deadline`, `error:model_unavailable`, …) |
| Prompt versions in the window | which prompt files answered, and when last seen |

### Offline evaluation tab

From the `evaluation.run` spans in Phoenix's `evaluators` project: one per `municipal-assistant-agent-eval run` (docs/evaluation.md).

- **Pass rate per run over time,** one colour per prompt version.
- **Run against run.** Only runs on the same dataset version can be compared (L5 ch5). The default comparison is the newest run of another prompt.
  - It shows every metric and category of both runs (D-035: `task_completed`, `trajectory_matches`, `write_safety`, …; for RAG `evidence_recall`, `citation_supported`, …), with the prompt, model, model calls, tokens, latency, notes and a link to the experiment.
  - Read the RAG metrics in pipeline order: evidence recall first, then the citations.
- **All runs** of the suite, in a table.

### Prompts tab

For each prompt file (`agent_system`, `agent_final_passages`, `agent_final_no_passages`):
- the version served live;
- the one `.env` selects;
- the versions on disk;
- the changelog entry and the text of the version in use.

## Code

`dashboard/` is a workspace member (`municipal-dashboard`), with its own dependencies: Streamlit, Plotly and the Phoenix client. None of them reaches the app image.

| Module | Role |
| --- | --- |
| `source.py` | reads Phoenix's REST API (`get_spans`); one table per kind of span |
| `metrics.py` | the measures, as pure functions of those tables |
| `charts.py`, `theme.py` | the figures and the visual system (dark surface, text contrast 17:1, chart colours at least 6.5:1) |
| `prompts.py` | prompt files, the `.env` selection, changelog entries |
| `app.py`, `launch.py` | the Streamlit page and its launcher |
| `demo.py` | invented, seeded spans for tests and the demo mode |

Tests: `uv run pytest tests/unit/dashboard`. They run the page headless (`streamlit.testing`) on the demo spans, with no Phoenix and no browser.

**Data volume:** Phoenix returns 100 spans per request, so a busy 7-day window takes many requests. Each kind of span is capped at `DASHBOARD_MAX_SPANS`, and the result is cached for one refresh interval.
