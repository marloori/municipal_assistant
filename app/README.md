# Municipal assistant: app

Python package (`src/municipal_assistant/`) for a chatbot over municipal documents. At the moment it provides a **multi-turn CLI chatbot** on top of OpenRouter, with history retention, context-window management and optional Phoenix tracing. The HTTP API, retrieval and ingestion are not built yet.

All commands below are run from this directory (`app/`) unless noted.

## Setup

```bash
uv sync                      # install dependencies from uv.lock
cp ../.env.example ../.env   # first time only, from the repo root
```

The single `.env` lives at the **repository root**. The app finds it from any working directory; a `.env` in the current directory, if present, overrides it, and real environment variables override both.

Set at least `OPENAI_API_KEY` (an OpenRouter key). Every variable is documented in `.env.example`. Never commit `.env`.

## Features

- **Multi-turn chat** per session. The full history is resent on every turn, since the model is stateless.
- **Context budget** (five zones: instructions, history, retrieved evidence, request, output buffer, plus a margin), sized by `CONTEXT_WINDOW`, `MAX_OUTPUT_TOKENS` and the other budget variables.
  - Instructions and the user's message are never truncated. If they do not fit, the turn is rejected.
  - Evidence chunks are dropped whole, least relevant first.
  - History is the flexible zone: once it exceeds `SUMMARY_TRIGGER_RATIO` of its share, older turns are summarised and the last `KEEP_RECENT_TURNS` stay verbatim. If summarising fails, the oldest complete turns are dropped instead. `HISTORY_STRATEGY=truncate` disables summaries.
  - The full transcript is always kept; only the prompt is trimmed.
- **Typed model errors** (authentication, rate limit, connection, timeout, server, bad request). A failed turn shows a clear message and is not saved.
- **Truncation detection**: answers cut by `MAX_OUTPUT_TOKENS` are flagged.
- **Local token estimates** (tiktoken) compared with the provider's real usage.
- Sessions are stored **in memory** for now, so they are lost when the process exits.

## Run the CLI

```bash
uv run municipal-assistant                      # interactive chat
uv run municipal-assistant -m "Ciao" -m "E gli orari?"   # scripted turns, one session
uv run municipal-assistant --stats              # print budget and token usage per reply
uv run municipal-assistant --session-id demo    # choose the session id
```

Interactive commands: `/new` (start a new session), `/history` (turn count and summary), `/exit`.

`--stats` prints, after each reply: the served model, latency, estimated vs provider input tokens, output and reasoning tokens, cost, budget utilisation, and how many turns were kept, dropped or summarised.

## Tracing (Phoenix)

`--trace` exports OpenTelemetry spans to a Phoenix collector. Start Phoenix in one terminal, run the chat with the flag in another, then open <http://localhost:6006>:

```bash
uv run phoenix serve
uv run municipal-assistant --trace
```

Without `--trace`, nothing is exported and no collector is needed. Settings: `PHOENIX_PROJECT_NAME`, `PHOENIX_COLLECTOR_ENDPOINT`, `TRACE_HIDE_PAYLOADS=true` (removes prompts and answers from the spans, keeping the metrics).

### One trace per conversation

Each CLI session is one trace, with every message as a child of the conversation root. Failed turns stay in the tree, in red, at their position in the conversation:

```
chat.conversation                 root, one per session
├─ chat.turn  #1                  one per message, failed attempts included
│  ├─ chat.summarize_history      only when old turns are compressed
│  ├─ chat.assemble_context
│  └─ Response                    the LLM call (automatic span)
├─ chat.turn  #2                  ERROR server
├─ chat.turn  #3                  retry of #2
└─ chat.conversation.end          totals; ERROR if any turn failed
```

- The tree appears **while you chat**: each span shows up in Phoenix about 5 seconds after it finishes. Refresh the trace to see new turns.
- `/new` closes the current conversation and starts a new trace. `/exit`, Ctrl-D and Ctrl-C close it too.
- `chat.message_number` counts every attempt, failed ones included. `chat.turn_index` is the position in the stored history, so a retry reuses the index of the message that failed (in the example, #2 and #3 share it).
- `chat.conversation.end` is added when the conversation closes. It holds `conversation.messages`, `turns_ok`, `turns_failed`, `failed_messages` and one `turn.failed` event per failure (message number and error kind).

To find conversations with failures, look for a red `chat.conversation.end` or red `chat.turn` spans. The root itself is never red, because it is sent before any turn runs. If the process is killed, the tree is still complete, but has no end span.

Outside the CLI (the future HTTP API, one request per turn), each turn is its own trace; Phoenix's **Sessions** view still groups them by `session.id`.

### Span contents

| Span | Content |
| --- | --- |
| `chat.conversation` | session id, first message number |
| `chat.turn` | session id, message number, turn index, prompt version, model requested vs served, token usage and cost, latency, truncation, local-estimate error, budget numbers, error kind on failure |
| `chat.assemble_context` | budget zones, tokens per zone, chunks and turns kept or dropped, events when history, summary or evidence is cut |
| `chat.summarize_history` | model, turns folded, tokens before and after, cost |
| LLM span (automatic) | full prompt and answer, parameters, token counts, session id, prompt template and version |
| `chat.conversation.end` | messages, turns ok and failed, failed message numbers, one `turn.failed` event per failure |

## Tests

```bash
uv run pytest                          # unit tests (live tests are excluded)
uv run pytest tests/unit               # same, explicitly
uv run pytest tests/smoke -m integration
```

- `tests/unit/`: no network. The real OpenAI SDK runs over a mocked transport, so request building and response parsing are exercised. Covers config, budget, prompt assembly with long conversations, the client and its errors, the chat service and its spans.
- `tests/smoke/`: **live, paid** OpenRouter calls, run only with `-m integration`. They need `OPENAI_API_KEY` and cover the connection, multi-turn conversations, span creation and live summarisation. They check structure, not answer quality.
- `tests/acceptance/`: the graded HTTP cases (not written yet).

The test process uses an in-memory span exporter, so Phoenix is not needed.

## Lint and type-check

```bash
uv run ruff check .
uv run ruff format --check .
uv run ty check src tests
```

## Layout

```
src/municipal_assistant/
  config.py      # settings: the only place that reads the environment
  cli.py         # terminal chat (`municipal-assistant`)
  tracing.py     # Phoenix / OpenTelemetry setup, used by --trace
  llm/           # OpenRouter client, typed errors, token counting
  chat/          # history, context budget, prompt assembly, chat service
  prompts/       # prompt templates (.txt) and loader
tests/           # unit/, smoke/ (acceptance/ to come)
data/corpus/     # PDFs for ingestion tests
```
