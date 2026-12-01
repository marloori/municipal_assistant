"""Evaluation of the chat agent behind `POST /chat` (L16, L18 ch7-8).

Two Phoenix datasets, each run as its own experiment:

- `municipal-assistant-agent`: the agent golden set (tests/eval/agent/v1/golden.json).
  Outcome *and* process: the tool trajectory, arguments, dependencies between tools,
  proposals and writes, judged on the last agent turn of each chat.
- `municipal-assistant-rag`: Luca's retrieval golden set (tests/eval/retrieval/v1), run
  through the whole agent. Retrieval and generation are scored separately (L16 ch1):
  did the evidence reach the model, and was it used, cited and abstained on correctly.

The agent itself is not changed: it is built as in `api/services.py`, and its model,
toolbox, retriever and case service are wrapped by recorders (`harness.py`).
"""
