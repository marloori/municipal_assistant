"""Terminal chat for trying the multi-turn assistant, with optional Phoenix tracing.

    uv run --project app municipal-assistant                    # interactive
    uv run --project app municipal-assistant --trace            # + Phoenix spans
    uv run --project app municipal-assistant -m "Ciao" -m "E poi?" --stats

Lifecycle follows L19's launcher: tracing is configured before any client is
created and flushed in `finally`, so spans are not lost on errors or Ctrl-C.
"""

import argparse
import asyncio
import sys
import uuid
from contextlib import ExitStack

from pydantic import ValidationError

from municipal_assistant.chat.service import ChatError, ChatReply, ChatService
from municipal_assistant.config import Settings, get_settings
from municipal_assistant.llm.client import LLMConfigurationError

HELP = "Commands: /new (new session), /history, /exit"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="municipal-assistant",
        description="Chat with the municipal assistant from the terminal.",
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        help="Export OpenTelemetry spans to a running Phoenix collector at "
        "PHOENIX_COLLECTOR_ENDPOINT (start it with `phoenix serve`)",
    )
    parser.add_argument(
        "--session-id", help="Session id to use (default: a new random id)"
    )
    parser.add_argument(
        "-m",
        "--message",
        action="append",
        help="Send this message non-interactively; repeat for several turns",
    )
    parser.add_argument(
        "--stats",
        action="store_true",
        help="Print context-budget and token usage after each reply",
    )
    return parser


def _print_reply(reply: ChatReply, show_stats: bool) -> None:
    print(f"assistant> {reply.text}\n")
    if reply.truncated:
        print("[warning] answer cut by MAX_OUTPUT_TOKENS\n", file=sys.stderr)
    if show_stats:
        s, llm = reply.stats, reply.llm
        print(
            f"  [turn {reply.turn_index}] model={llm.model} status={llm.status} "
            f"latency={llm.latency_seconds:.2f}s\n"
            f"  tokens: estimated_input={s.estimated_input_tokens} "
            f"provider_input={llm.input_tokens} output={llm.output_tokens} "
            f"(reasoning={llm.reasoning_tokens}) cost={llm.cost}\n"
            f"  context: {s.utilisation_pct}% of {s.input_budget} input tokens, "
            f"turns in prompt={s.turns_in_prompt}/{s.turns_total} "
            f"dropped={s.turns_dropped} summarised={s.turns_summarized} "
            f"summary={reply.summary}\n"
            f"  output: urgency={reply.output['urgency_level']} "
            f"fields={_present_fields(reply)}\n",
            file=sys.stderr,
        )


def _present_fields(reply: ChatReply) -> dict[str, object]:
    return {k: v for k, v in reply.output["fields"].items() if v is not None}


async def _send(service: ChatService, session_id: str, text: str, stats: bool) -> bool:
    try:
        reply = await service.reply(session_id, text)
    except ChatError as exc:
        cause = f" ({exc.__cause__})" if exc.__cause__ else ""
        print(f"assistant> {exc.user_message}\n", file=sys.stderr)
        print(f"  [error] {exc.kind}{cause}\n", file=sys.stderr)
        for error in exc.contract_errors:
            print(f"  [contract] {error}", file=sys.stderr)
        return False
    _print_reply(reply, stats)
    return True


async def _run(args: argparse.Namespace, settings: Settings) -> int:
    service = ChatService.from_settings(settings)
    session_id = args.session_id or uuid.uuid4().hex
    # One `chat.conversation` span per session: /new closes it and opens another.
    conversation = ExitStack()
    conversation.enter_context(service.conversation(session_id))
    try:
        if args.message:
            results = [
                await _send(service, session_id, text, args.stats)
                for text in args.message
            ]
            return 0 if all(results) else 1

        print(f"session {session_id}. {HELP}")
        while True:
            try:
                line = (await asyncio.to_thread(input, "you> ")).strip()
            except EOFError:
                return 0
            if line in {"/exit", "/quit"}:
                return 0
            if line == "/new":
                conversation.close()
                session_id = uuid.uuid4().hex
                conversation.enter_context(service.conversation(session_id))
                print(f"session {session_id}")
            elif line == "/history":
                stored = await service.store.get(session_id)
                print(
                    f"{len(stored.turns)} turns stored, "
                    f"{stored.summarized_turns} summarised"
                )
                if stored.summary:
                    print(f"summary:\n{stored.summary.text}")
            elif line:
                await _send(service, session_id, line, args.stats)
    finally:
        conversation.close()  # end the root span before the exporter flushes
        await service.aclose()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = get_settings()
    except ValidationError as exc:
        # Pydantic hides SecretStr values, so this never prints the key.
        print(
            f"Configuration error (check .env / environment):\n{exc}", file=sys.stderr
        )
        return 2

    provider = None
    if args.trace:
        from municipal_assistant.tracing import setup_tracing

        provider = setup_tracing(settings)
    try:
        return asyncio.run(_run(args, settings))
    except LLMConfigurationError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    finally:
        if provider is not None:
            from municipal_assistant.tracing import shutdown_tracing

            shutdown_tracing(provider)
            print(
                f"Traces sent to Phoenix project '{settings.phoenix_project_name}'",
                file=sys.stderr,
            )


if __name__ == "__main__":
    raise SystemExit(main())
