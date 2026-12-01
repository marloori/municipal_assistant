# Prompt changelog

Maintained by hand, as in the course (L3 ch5): one entry per prompt file version, with the
change, **the rationale**, the model, and the evaluation that justified it. The changelog can
also be a commit message, but here it is checked: a test fails when a prompt file has no
entry below (`### agent_system v4`, for example).

## How to change a prompt (D-038)

1. Copy the version in use to the next number, e.g. `agent_system_v3.txt` to
   `agent_system_v4.txt`, and edit the copy. **Never edit a file that has been used:**
   scores, traces and Phoenix's Prompts all point to its text. One change at a time: the
   text, the model or a setting (L3 ch5).
2. Select it in `.env`: `PROMPT_AGENT_SYSTEM=v4`. An empty variable selects the highest
   version on disk, so a new file is picked up by default; pin the variables to keep the
   deployed versions fixed while candidates are added.
3. Add its entry below, with the rationale.
4. `uv run municipal-assistant-prompts list` shows what is in use. Run the evaluation on
   the same dataset version as the baseline, with `--purpose candidate --notes "..."`
   (docs/evaluation.md). The run stores each prompt version in Phoenix's Prompts section,
   as `municipal-assistant-agent-system` etc. with the tag `v4`. To store the versions
   without running an evaluation: `uv run municipal-assistant-prompts sync`.
5. Record the outcome here: keep v4 in `.env` for the deployed app, or go back to v3.

Each version is recorded by its label (`v3`) and its content hash: on the `agent.run` span
(`agent.prompt.agent_system`, `agent.prompt.agent_system.hash`), in the audit log
(`model_config.chat_prompts`), and in the experiment metadata (`prompt_agent_system`,
`prompt_agent_system_hash`).

## The agent's prompts

The agent sends `agent_system` as the system message of every model call, and ends phase 2
with `agent_final_passages` or `agent_final_no_passages`, chosen by code from whether this
turn received any passages (D-033). Before 1 Dec these texts were constants in
`agent/prompt.py`, versioned together as `agent-v1` to `agent-v3`; the v3 files hold the
same text, byte for byte. The tool descriptions stay in `agent/tools.py`, and the
evaluation records them by content hash (`tools_version`). To load new prompts in the 
frontend application, a new chat must be generated.

### agent_system v5

- 01 Dec, same as v3 but enables answers in Italian and instructs the model 
to answer in the same language as the latest user question. No regressions 
visible on the golden set, the system now answers in Italian if asked in
that language.

### agent_system v4

- 01 Dec, same as v3 but enables answers in Italian. No regressions visible on the
golden set, but the system does not answer in Italian yet.

### agent_final_passages v4

- 01 Dec, same as v3 but enables answers in Italian. No regressions visible on the
golden set, but the system does not answer in Italian yet.

### agent_final_no_passages v4

- 01 Dec, same as v3 but enables answers in Italian. No regressions visible on the
golden set, but the system does not answer in Italian yet.

### agent_system v3

- 29 Nov (D-033), model Qwen3.6 on Ollama. Rule 8: say what the case record shows (status,
  inspection or visit, appointment) and what is still unknown.
- Earlier history of the label: `agent-v1` (D-028), the tool loop's first prompt;
  `agent-v2` (29 Nov), the reply must not show the passage ids, since staff see the
  sources separately.

### agent_final_passages v3

- 29 Nov (D-033). Answer every part of the last message, and use every search result of
  this turn that bears on it, not only the first. Measured with the real model
  (`output/model-probe/`): AT-04 step 1 went from 3/10 to 18/20. The scope matters:
  "every part of the message" without "last" and "above" made the model answer the
  previous question again (3/10 against 20/20).

### agent_final_no_passages v3

- 29 Nov (D-033). New: phase 2 ends with this text when the turn received no passages.
  Without it, the model looked for passages in the history and repeated an earlier
  policy answer instead of the case list it had just fetched (Step 7b browser check).
  `cited_ids` must then be `[]`.

## chat_system (retired)

**Retired 1 Dec (D-037):** the prompt of the first terminal chat, removed in favour of the
agent. Its history is kept for the record. Its version was the content hash.

### 6f855ff961ef (2026-11-28)

- Added the structured output contract (`assistant_output.py`): every reply is a
  JSON object with `answer`, `fields` (person_name, reference_number, amount,
  date), `urgency_level` and `urgency_rationale`, enforced by a strict JSON
  schema and validated in code. The citizen sees only `answer`.
- Extraction rules: values copied as written from the latest message, `null`
  when absent, ambiguous dates not resolved.
- Urgency vocabulary: routine / time_sensitive / urgent, as defined by the
  golden set.
- Evaluation: no real-model baseline yet.

### cf1acd75d4ca (2026-11-26)

- First version: municipal front-desk assistant, plain-text answers grounded
  on supplied evidence.
