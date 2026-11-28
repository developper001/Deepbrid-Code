"""Headless CLI independent of Tkinter.

Usage:
    python -m src.cli agent "fix the failing test" --project . --yes
    python -m src.cli chat "summarize this" --stream

A Premium Deepbrid API key is read from (in order) ``--api-key``, the
``DEEPBRID_API_KEY`` environment variable, or the OS credential store used by
the desktop app. Nothing here imports Tkinter.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .agent import AgentLoop, AgentResult
from .ai_api import DeepbridApiClient, DeepbridApiError
from .context import read_text_context
from .settings import API_KEY, KEYRING_SERVICE, SecretStorageError, SettingsStore, default_database_path
from .terminal_tools import DEFAULT_TERMINAL_COMMAND_WHITELIST

ENV_API_KEY = "DEEPBRID_API_KEY"


def _resolve_api_key(args: argparse.Namespace) -> str:
    if args.api_key:
        return args.api_key.strip()
    env_key = os.environ.get(ENV_API_KEY, "").strip()
    if env_key:
        return env_key
    try:
        store = SettingsStore(default_database_path())
        stored = store.get_secret(API_KEY) or ""
    except (SecretStorageError, OSError):
        stored = ""
    return stored.strip()


def _build_context(paths: list[str], project_root: Path) -> str:
    sections: list[str] = []
    for raw in paths:
        path = Path(raw)
        if not path.is_absolute():
            path = (project_root / path)
        try:
            text = read_text_context(path.resolve(strict=True))
        except (OSError, ValueError) as error:
            raise SystemExit(f"Could not add context file {raw!r}: {error}")
        sections.append(f"--- {path.as_posix()} ---\n{text}")
    return "\n\n".join(sections)


def _make_approver(assume_yes: bool):
    if assume_yes:
        return lambda command, cwd: True

    def ask(command: str, cwd: Path) -> bool:
        print(
            f"\nThe assistant requests this allowlisted command:\n\n  {command}\n\n"
            f"Working directory:\n  {cwd}\n",
            file=sys.stderr,
        )
        try:
            answer = input("Run it? [y/N] ").strip().lower()
        except EOFError:
            return False
        return answer in {"y", "yes"}

    return ask


def _cmd_agent(args: argparse.Namespace) -> int:
    api_key = _resolve_api_key(args)
    if not api_key:
        print(
            f"No Deepbrid Premium API key. Pass --api-key, set {ENV_API_KEY}, "
            "or save it in the app's credential store.",
            file=sys.stderr,
        )
        return 2

    project_root = Path(args.project).expanduser().resolve()
    if not project_root.is_dir():
        print(f"Project folder does not exist: {project_root}", file=sys.stderr)
        return 2

    task = args.task.strip()
    if not task:
        print("Provide a non-empty task.", file=sys.stderr)
        return 2

    context = _build_context(args.context, project_root) if args.context else ""

    json_events = args.json
    def on_event(name: str, payload: object) -> None:
        if json_events:
            print(json.dumps({"event": name, "payload": payload}, ensure_ascii=False, default=str), file=sys.stderr)
        elif name in {"command-approved", "command-result", "command-denied", "protocol-error"}:
            print(f"[{name}] {payload}", file=sys.stderr)

    client = DeepbridApiClient(api_key)
    loop = AgentLoop(
        client,
        model=args.model,
        assistant=args.assistant,
        use_web=args.web,
        project_root=project_root,
        whitelist=tuple(args.whitelist) if args.whitelist else DEFAULT_TERMINAL_COMMAND_WHITELIST,
        allow_terminal=not args.no_tools,
        approve=_make_approver(args.yes),
        max_steps=args.max_steps,
        max_terminal_calls=args.max_terminal_calls,
        temporary=not args.no_temporary,
        on_event=on_event,
    )

    try:
        result = loop.run(task, context=context)
    except DeepbridApiError as error:
        print(f"Deepbrid API error: {error}", file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Agent failed: {error}", file=sys.stderr)
        return 1

    return _emit_result(result, args)


def _cmd_chat(args: argparse.Namespace) -> int:
    api_key = _resolve_api_key(args)
    if not api_key:
        print(
            f"No Deepbrid Premium API key. Pass --api-key, set {ENV_API_KEY}, "
            "or save it in the app's credential store.",
            file=sys.stderr,
        )
        return 2
    message = args.message.strip()
    if not message:
        print("Provide a non-empty message.", file=sys.stderr)
        return 2
    client = DeepbridApiClient(api_key)
    try:
        if args.stream:
            def on_event(name: str, payload: object) -> None:
                if name in {"", "message", "stream:", "stream:message"} and isinstance(payload, dict):
                    text = payload.get("t")
                    if isinstance(text, str):
                        print(text, end="", flush=True)
            response = client.chat_stream(
                message,
                model=args.model,
                use_web=args.web,
                conversation_id=args.conversation_id,
                assistant=args.assistant,
                temporary=args.temporary,
                on_event=on_event,
            )
            print()
            text = response.content
        else:
            text, _conversation_id = client.chat(
                message,
                model=args.model,
                use_web=args.web,
                conversation_id=args.conversation_id,
                assistant=args.assistant,
                temporary=args.temporary,
            )
    except DeepbridApiError as error:
        print(f"Deepbrid API error: {error}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"answer": text}, ensure_ascii=False))
    elif not args.stream:
        print(text)
    return 0


def _emit_result(result: AgentResult, args: argparse.Namespace) -> int:
    if args.json:
        print(json.dumps({
            "answer": result.answer,
            "conversation_id": result.conversation_id,
            "steps": result.steps,
            "tool_calls": [
                {
                    "command": c.command,
                    "working_directory": str(c.working_directory),
                    "exit_code": c.exit_code,
                    "stdout": c.stdout,
                    "stderr": c.stderr,
                }
                for c in result.tool_calls
            ],
            "stopped": result.stopped,
            "protocol_retries": result.protocol_retries,
            "max_steps_reached": result.max_steps_reached,
        }, ensure_ascii=False))
    else:
        print(result.answer)
        if result.max_steps_reached:
            print("\n[stopped: reached max steps]", file=sys.stderr)
    return 0 if not result.max_steps_reached else 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="deepbrid", description="Headless Deepbrid coding agent (no Tkinter).")
    sub = parser.add_subparsers(dest="command", required=True)
    api_key_help = f"Deepbrid Premium API key (else ${ENV_API_KEY} or keyring '{KEYRING_SERVICE}')."

    agent = sub.add_parser("agent", help="Run a headless coding-agent task.")
    agent.add_argument("--api-key", default=None, help=api_key_help)
    agent.add_argument("task", help="What the agent should do.")
    agent.add_argument("--project", default=".", help="Project root (default: current directory).")
    agent.add_argument("--model", default=None)
    agent.add_argument("--assistant", default=None)
    agent.add_argument("--web", action="store_true", help="Enable web search.")
    agent.add_argument("--context", action="append", default=[], help="Add a text file as context (repeatable).")
    agent.add_argument("--no-tools", action="store_true", help="Disable terminal tools.")
    agent.add_argument("--yes", action="store_true", help="Auto-approve allowlisted commands (still whitelisted; sandboxed only by the whitelist).")
    agent.add_argument("--whitelist", action="append", default=None, help="Override command whitelist (repeatable).")
    agent.add_argument("--max-steps", type=int, default=12)
    agent.add_argument("--max-terminal-calls", type=int, default=8)
    agent.add_argument("--no-temporary", action="store_true", help="Persist the conversation instead of temporary.")
    agent.add_argument("--json", action="store_true", help="Emit JSON result; events as JSON on stderr.")
    agent.set_defaults(func=_cmd_agent)

    chat = sub.add_parser("chat", help="Single-shot Deepbrid chat (no tools).")
    chat.add_argument("--api-key", default=None, help=api_key_help)
    chat.add_argument("message")
    chat.add_argument("--model", default=None)
    chat.add_argument("--assistant", default=None)
    chat.add_argument("--conversation-id", default=None)
    chat.add_argument("--web", action="store_true")
    chat.add_argument("--stream", action="store_true", help="Stream tokens.")
    chat.add_argument("--temporary", action="store_true", help="Don't keep in history / don't use memory.")
    chat.add_argument("--json", action="store_true")
    chat.set_defaults(func=_cmd_chat)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
