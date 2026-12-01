# Prompt changelog

Maintained by hand (as in the course evaluation workflow). The version of a
prompt is the first 12 characters of the SHA-256 of its file content
(`prompts/loader.py`). It appears as `chat.prompt.version` in chat traces, as
`prompt_version` in evaluation results, and in the metadata of the matching
version of the `municipal-assistant-chat-system` prompt in Phoenix.

Record every change with its rationale and the evaluation run that justified it.

**Retired 1 Dec (D-037):** `chat_system` belonged to the first terminal chat, removed
in favour of the agent. Its history is kept below. The agent's prompt lives in
`agent/prompt.py`, labelled `PROMPT_VERSION` and stored in Phoenix as
`municipal-assistant-agent` (docs/evaluation.md).

## chat_system

### 6f855ff961ef (2026-11-28)

- Added the structured output contract (`assistant_output.py`): every reply is a
  JSON object with `answer`, `fields` (person_name, reference_number, amount,
  date), `urgency_level` and `urgency_rationale`, enforced by a strict JSON
  schema and validated in code. The citizen sees only `answer`.
- Extraction rules: values copied as written from the latest message, `null`
  when absent, ambiguous dates not resolved.
- Urgency vocabulary: routine / time_sensitive / urgent, as defined by the
  golden set.
- Evaluation: no real-model baseline yet. Run
  `municipal-assistant-phoenix-eval run --dataset-version latest --purpose baseline`.

### cf1acd75d4ca (2026-11-26)

- First version: municipal front-desk assistant, plain-text answers grounded
  on supplied evidence.
