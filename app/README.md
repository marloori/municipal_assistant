# Municipal assistant: app

Python package (`src/municipal_assistant/`) for a chatbot over municipal documents. At the moment it provides a **multi-turn CLI chatbot** on top of OpenRouter, with a structured output contract, history retention, context-window management, optional Phoenix tracing, and a **golden-set evaluation** that runs locally or as versioned Phoenix experiments. The HTTP API, retrieval and ingestion are not built yet.

All commands below are run from the **repository root**. The repository is one uv workspace (D-001, D-036): one `uv.lock` and one `.venv`, at the root, for the app, the dummy case service and every dev tool. Do not run uv from `app/`: there `uv sync` would install this package's dependencies only, and remove the rest.

## Setup

```bash
uv sync                      # every member and every dependency group, from the root uv.lock
cp .env.example .env         # first time only
```

The single `.env` lives at the **repository root**. The app finds it from any working directory; a `.env` in the current directory, if present, overrides it, and real environment variables override both.

Set at least `OPENAI_API_KEY` (an OpenRouter key). Every variable is documented in `.env.example`. Never commit `.env`.

## Features

- **Multi-turn chat** per session. The full history is resent on every turn, since the model is stateless.
- **Structured output contract** (`assistant_output.py`). Every reply is one JSON object:
  - `answer`: the natural-language reply. It is the **only** part shown to the citizen and the only part kept in the history.
  - `fields`: `person_name`, `reference_number`, `amount` and `date`, copied as written from the latest message, or `null`.
  - `urgency_level` (`routine`, `time_sensitive` or `urgent`) and `urgency_rationale`.

  A strict JSON schema enforces the contract at the API, and every reply is validated again in code. A reply that breaks it (including one cut by `MAX_OUTPUT_TOKENS`) is rejected with a "please try again" message and not stored. The extracted fields and the urgency are returned in `ChatReply.output`, recorded in the trace, and shown by `--stats`.
- **Context budget** (five zones: instructions, history, retrieved evidence, request, output buffer, plus a margin), sized by `CONTEXT_WINDOW`, `MAX_OUTPUT_TOKENS` and the other budget variables.
  - Instructions and the user's message are never truncated. If they do not fit, the turn is rejected.
  - Evidence chunks are dropped whole, least relevant first.
  - History is the flexible zone: once it exceeds `SUMMARY_TRIGGER_RATIO` of its share, older turns are summarised and the last `KEEP_RECENT_TURNS` stay verbatim. If summarising fails, the oldest complete turns are dropped instead. `HISTORY_STRATEGY=truncate` disables summaries.
  - The full transcript is always kept; only the prompt is trimmed.
- **Typed model errors** (authentication, rate limit, connection, timeout, server, bad request). A failed turn shows a clear message and is not saved.
- **Truncation detection**: replies cut by `MAX_OUTPUT_TOKENS` are flagged in the trace (and break the contract, see above).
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

`--stats` prints, after each reply: the served model, latency, estimated vs provider input tokens, output and reasoning tokens, cost, budget utilisation, how many turns were kept, dropped or summarised, and the extracted output (`urgency=... fields={...}`).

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

The web API (one request per turn) builds the same tree per chat, with the agent, its tools, retrieval and the case service under each turn: see [docs/tracing.md](../docs/tracing.md) for the whole span tree, the `TRACE_ENABLED` switch and `municipal-assistant-serve --trace`.

### Span contents

| Span | Content |
| --- | --- |
| `chat.conversation` | session id, first message number |
| `chat.turn` | session id, message number, turn index, prompt version, model requested vs served, token usage and cost, latency, truncation, local-estimate error, budget numbers, error kind on failure; contract outcome (`chat.output.contract_valid`, urgency level, which fields were found, contract errors and the raw output on a violation). Field values and the rationale follow `TRACE_HIDE_PAYLOADS` |
| `chat.assemble_context` | budget zones, tokens per zone, chunks and turns kept or dropped, events when history, summary or evidence is cut |
| `chat.summarize_history` | model, turns folded, tokens before and after, cost |
| LLM span (automatic) | full prompt and answer, parameters, token counts, session id, prompt template and version |
| `chat.conversation.end` | messages, turns ok and failed, failed message numbers, one `turn.failed` event per failure |

## Evaluation (golden set)

This section covers the terminal chat's golden set. The agent behind `POST /chat` and RAG through the agent have their own suites and Phoenix experiments (`municipal-assistant-agent-eval`); [docs/evaluation.md](../docs/evaluation.md) maps every evaluation in the repository.

`src/municipal_assistant/evaluation/` adapts the course evaluation (`context/evaluation/`). The golden set `evaluation/dataset.json` (`workshop-2-golden-v1`) has 10 single-message cases:

- **5 `extract-` cases**: the extracted `fields` must match the reference. Names and text are compared case- and whitespace-insensitively, amounts as decimals, and a `null` reference must stay `null`.
- **5 `urgency-` cases**: the `urgency_level` must match the reference.

Each case runs through the real chat path (`ChatService.reply` on a fresh session), so the evaluated prompt, schema and validation are exactly the chatbot's. A contract violation is a failed case; an API error stops the run. Scores measure the prompt and model, not the dataset: never edit a case to make it pass.

### Local run

```bash
mkdir -p evaluation-results
uv run municipal-assistant-eval > evaluation-results/run.json
jq '.aggregates' evaluation-results/run.json
jq '.cases[] | select(.passed == false) | {case_id, expected, output, errors}' evaluation-results/run.json
```

The JSON has per-case results and latency, aggregates per dimension and per tag, the prompt version, the run provenance (model, decoding settings, git commit, start time) and the duration. Exit code: `0` all passed, `1` some failed, `2` configuration or API error. `evaluation-results/` is git-ignored.

### Phoenix run (versioned)

With Phoenix running (`uv run phoenix serve`):

```bash
uv run municipal-assistant-phoenix-eval upload                 # sync the dataset
uv run municipal-assistant-phoenix-eval run --dataset-version latest --purpose baseline
uv run municipal-assistant-phoenix-eval run --dataset-version <VERSION_ID> --purpose candidate
uv run municipal-assistant-phoenix-eval run --dry-run 3        # wiring test, nothing saved
```

What gets versioned in Phoenix:

| Record | How it is versioned |
| --- | --- |
| Dataset `municipal-assistant-golden` | `upload` sends each case with its `case_id` as a stable id. Phoenix compares the cases with its latest version: a new dataset version is created only when something changed (edited cases are patched, removed ones deleted, new ones added). Re-running `upload` on the same file changes nothing. |
| Prompt `municipal-assistant-chat-system` | stored in Phoenix's **Prompts** tab. A new prompt version is created only when `chat_system.txt` changes; its metadata holds the content hash (the `chat.prompt.version` of the traces). |
| Experiment (one per `run`) | pinned to one dataset version (`latest` is resolved to its id and recorded). The default name is `<prompt>@<hash>-<model>-<purpose>`. Its metadata records the prompt hash and Phoenix prompt version id, the model, reasoning effort, max output tokens, git commit and dirty flag, the start time (UTC), the purpose, and the dataset version id. Phoenix times every example run. |

Evaluators: `contract_valid` (all cases), `extraction_fields_match` and `urgency_level_matches` (each `not_applicable` outside its own dimension). Every example's `chat.turn` and LLM spans are attached to its experiment run, so a failing score opens the exact model call.

#### One evaluation trace per run

The scoring of a run is one trace in the Phoenix project **`evaluators`**, shaped like a chat conversation:

```
evaluation.run                         one per `run`, CHAIN
├─ evaluation.example extract-001      one per case, in dataset order
│  ├─ Evaluation: contract_valid       EVALUATOR
│  ├─ Evaluation: extraction_fields_match
│  └─ Evaluation: urgency_level_matches    not_applicable for this case
├─ ...
└─ evaluation.example urgency-005      ERROR: failed: contract_valid, urgency_level_matches
```

- **`evaluation.run`** carries everything needed to identify and compare runs:
  - the run: `evaluation.experiment.id` and `.url` (the experiment in the *Datasets & Experiments* tab), purpose, `started_at` (UTC);
  - the versions: `evaluation.prompt.version` (content hash) and `.phoenix_version_id` (the version in the *Prompts* tab), dataset id and version, model, reasoning effort, git commit and dirty flag;
  - the timing: `duration_seconds` (the whole run), `task_phase_seconds`, `evaluation_phase_seconds`, and task latency mean, p50 and max (each example's whole chat turn);
  - the model usage: `evaluation.llm.*` totals of calls, input, output and reasoning tokens, `cost` (OpenRouter's reported cost; empty if the provider sends none), and model latency mean and max;
  - the outcome: cases passed and failed, pass rate, and pass rate per evaluator.

  Its input and output show the run settings and a JSON summary, and the experiment metadata is in its *metadata* column.
- **Red means attention**: a failed case is ERROR, and so is its failing evaluator; the root is ERROR when any case failed. `not_applicable` scores are neutral.
- **Links both ways**: every score in the experiment points at this trace, and the experiment's metadata stores `evaluation_trace_id`. Each `evaluation.example` stores the `experiment_run_id` and the `task_trace_id` of the model call it scored.

Why the run scores its own results: Phoenix's built-in evaluator runner starts every evaluator span as a separate root trace, so a run would appear as 30 unrelated traces. Here the experiment runs only the tasks, and the same evaluators run under the `evaluation.run` span; the results are posted to the experiment through Phoenix's evaluation API, so the Experiments tab looks the same. A dry run creates no trace and posts nothing.

To change the golden set, edit `dataset.json`, bump its `version`, and run `upload`. To compare prompts, run a baseline, change the prompt, then run a candidate on the **same** dataset version and compare the two experiments in Phoenix. Record the change in `prompts/changelog.md`.

`PHOENIX_BASE_URL` (default `http://localhost:6006`) is the REST address used here; `PHOENIX_DATASET_VERSION` can replace `--dataset-version`. Both commands read the normal settings, so `OPENAI_API_KEY` must be set even for `upload`.

## Tests

```bash
uv run pytest tests/unit/chat_service  # this package's chat and evaluation tests
uv run pytest                          # the whole suite (live tests are excluded)
uv run pytest tests/smoke -m live      # live, paid model calls
```

- `tests/unit/chat_service/` (in the root `tests/`): no network. The real OpenAI SDK runs over a mocked transport, so request building and response parsing are exercised. Covers config, budget, prompt assembly with long conversations, the client and its errors, the chat service and its spans, the output contract, and the evaluation (dataset, scorers, runner, Phoenix dataset and prompt versioning against a fake client).
- `tests/smoke/`: **live, paid** OpenRouter calls, run only with `-m live`. They need `OPENAI_API_KEY` and cover the connection, multi-turn conversations with the output contract, span creation and live summarisation. They check structure, not answer quality.
- `tests/acceptance/`: the graded HTTP cases.

The test process uses an in-memory span exporter, so Phoenix is not needed.

## Lint and type-check

```bash
uv run ruff check .
uv run ruff format --check .
uv run ty check app/src tests
```

## Layout

```
src/municipal_assistant/
  config.py      # settings: the only place that reads the environment
  assistant_output.py  # output contract: validator + strict JSON schema
  cli.py         # terminal chat (`municipal-assistant`)
  tracing.py     # Phoenix / OpenTelemetry setup, used by --trace
  llm/           # OpenRouter client, typed errors, token counting
  chat/          # history, context budget, prompt assembly, chat service
  prompts/       # prompt templates (.txt), loader, changelog.md
  evaluation/    # golden set, scorers, local and Phoenix runners
data/corpus/     # PDFs for ingestion tests
```

The tests live in the root `tests/`, with the rest of the repository's: `tests/unit/chat_service/` and `tests/smoke/`.
