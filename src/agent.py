"""UI-free coding-agent core.

Reuses :class:`DeepbridApiClient`, :mod:`context`, and :mod:`terminal_tools`
without any Tkinter dependency, so it can back a CLI, a test, or a server.
Deepbrid has no native tool calling; this reimplements the constrained
terminal-tool protocol from :mod:`terminal_tools` in a headless loop.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .ai_api import AiChatResponse, DeepbridApiClient
from .terminal_tools import (
    DEFAULT_TERMINAL_COMMAND_WHITELIST,
    TerminalCommandResult,
    add_terminal_tool_instructions,
    parse_terminal_tool_request,
    run_allowed_terminal_command,
)

MAX_AGENT_STEPS = 12
MAX_TERMINAL_CALLS = 8
MAX_PROTOCOL_RETRIES = 2

# approve(command, working_directory) -> bool ; default denies (safe).
ApproveFn = Callable[[str, Path], bool]
# on_event(name, payload) streaming/progress callback.
EventFn = Callable[[str, object], None]


@dataclass
class AgentResult:
    answer: str
    conversation_id: str | None
    steps: int
    tool_calls: list[TerminalCommandResult] = field(default_factory=list)
    stopped: bool = False
    protocol_retries: int = 0
    max_steps_reached: bool = False


def _deny(command: str, working_directory: Path) -> bool:
    return False


class AgentLoop:
    """A headless coding-agent loop over Deepbrid chat + safe terminal tools."""

    def __init__(
        self,
        client: DeepbridApiClient,
        *,
        model: str | None = None,
        assistant: str | None = None,
        use_web: bool = False,
        project_root: Path | None = None,
        whitelist: tuple[str, ...] | list[str] = DEFAULT_TERMINAL_COMMAND_WHITELIST,
        allow_terminal: bool = True,
        approve: ApproveFn | None = None,
        max_steps: int = MAX_AGENT_STEPS,
        max_terminal_calls: int = MAX_TERMINAL_CALLS,
        max_protocol_retries: int = MAX_PROTOCOL_RETRIES,
        temporary: bool = True,
        on_event: EventFn | None = None,
    ) -> None:
        self.client = client
        self.model = model
        self.assistant = assistant
        self.use_web = use_web
        self.project_root = project_root.resolve() if project_root is not None else None
        self.whitelist = tuple(whitelist)
        self.allow_terminal = allow_terminal and self.project_root is not None
        self.approve: ApproveFn = approve or _deny
        self.max_steps = max(1, max_steps)
        self.max_terminal_calls = max(0, max_terminal_calls)
        self.max_protocol_retries = max(0, max_protocol_retries)
        self.temporary = temporary
        self.on_event = on_event
        self.conversation_id: str | None = None

    # -- public ---------------------------------------------------------
    def run(
        self,
        task: str,
        *,
        context: str = "",
        attachment_paths: list[Path] | None = None,
    ) -> AgentResult:
        tool_mode = self.allow_terminal
        message = task.strip()
        if context.strip():
            message = f"{message}\n\n{context.strip()}"
        if tool_mode:
            message = add_terminal_tool_instructions(message, self.whitelist)

        attachments = list(attachment_paths or [])
        tool_calls: list[TerminalCommandResult] = []
        protocol_retries = 0
        terminal_calls = 0
        steps = 0

        while steps < self.max_steps:
            steps += 1
            response = self._chat(message, attachments if steps == 1 else [])
            attachments = []
            if response.conversation_id is not None:
                self.conversation_id = response.conversation_id

            command = None
            if tool_mode and not response.stopped:
                try:
                    command = parse_terminal_tool_request(response.content, self.whitelist)
                except ValueError as error:
                    if protocol_retries < self.max_protocol_retries:
                        protocol_retries += 1
                        self._emit("protocol-error", {"error": str(error), "retry": protocol_retries})
                        message = add_terminal_tool_instructions(
                            _correction(str(error)),
                            self.whitelist,
                        )
                        continue
                    # Too many malformed requests: return what we have.
                    return AgentResult(
                        answer=response.content,
                        conversation_id=self.conversation_id,
                        steps=steps,
                        tool_calls=tool_calls,
                        stopped=response.stopped,
                        protocol_retries=protocol_retries,
                    )

            if command is not None:
                if terminal_calls >= self.max_terminal_calls:
                    message = add_terminal_tool_instructions(
                        "Command not run: per-turn command limit reached. "
                        "Answer with what you have.",
                        self.whitelist,
                    )
                    continue
                terminal_calls += 1
                cwd = self.project_root or Path.cwd()
                if not self.approve(command, cwd):
                    self._emit("command-denied", {"command": command})
                    message = add_terminal_tool_instructions(
                        f"Command not run: user declined.\nCommand: {command}",
                        self.whitelist,
                    )
                    continue
                self._emit("command-approved", {"command": command, "cwd": str(cwd)})
                try:
                    result = run_allowed_terminal_command(command, cwd, self.whitelist)
                except (OSError, RuntimeError, ValueError) as error:
                    message = add_terminal_tool_instructions(
                        f"Command failed to run: {error}",
                        self.whitelist,
                    )
                    continue
                tool_calls.append(result)
                self._emit("command-result", {"command": command, "exit_code": result.exit_code})
                message = add_terminal_tool_instructions(
                    _format_tool_result(result),
                    self.whitelist,
                )
                continue

            return AgentResult(
                answer=response.content,
                conversation_id=self.conversation_id,
                steps=steps,
                tool_calls=tool_calls,
                stopped=response.stopped,
                protocol_retries=protocol_retries,
            )

        return AgentResult(
            answer="",
            conversation_id=self.conversation_id,
            steps=steps,
            tool_calls=tool_calls,
            stopped=False,
            protocol_retries=protocol_retries,
            max_steps_reached=True,
        )

    # -- internals ------------------------------------------------------
    def _chat(self, message: str, attachments: list[Path]) -> AiChatResponse:
        return self.client.chat_stream(
            message,
            model=self.model,
            use_web=self.use_web,
            conversation_id=self.conversation_id,
            assistant=self.assistant,
            attachment_paths=attachments,
            temporary=self.temporary and self.conversation_id is None,
            on_event=self._on_stream_event,
        )

    def _on_stream_event(self, name: str, payload: object) -> None:
        self._emit(f"stream:{name or 'message'}", payload)

    def _emit(self, name: str, payload: object) -> None:
        if self.on_event is not None:
            self.on_event(name, payload)


def _correction(reason: str) -> str:
    return (
        "Your previous response was not a valid terminal tool request.\n"
        f"Reason: {reason}\n"
        "Reply with ONLY one JSON object and nothing else, no Markdown, no "
        "code fences, no prose:\n"
        '{"deepbrid_tool":"terminal","command":"EXACT_COMMAND"}\n'
        "Use an allowed command exactly. If no command is needed, answer normally."
    )


def _format_tool_result(result: TerminalCommandResult) -> str:
    return (
        f"Command: {result.command}\n"
        f"Working directory: {result.working_directory}\n"
        f"Exit code: {result.exit_code}\n"
        f"Standard output:\n{result.stdout or '(empty)'}\n"
        f"Standard error:\n{result.stderr or '(empty)'}"
    )
