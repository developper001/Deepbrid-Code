from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from src.agent import AgentLoop
from src.ai_api import AiChatResponse
from src.terminal_tools import TerminalCommandResult


def _response(content: str, conversation_id: str | None = "7", stopped: bool = False) -> AiChatResponse:
    return AiChatResponse(content=content, conversation_id=conversation_id, stopped=stopped)


class AgentLoopTests(unittest.TestCase):
    def test_headless_loop_requests_and_runs_allowlisted_command_then_answers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.txt").write_text("hello", encoding="utf-8")
            client = MagicMock()
            client.chat_stream.side_effect = [
                _response('{"deepbrid_tool":"terminal","command":"ls"}'),
                _response("Done; the project has a.txt."),
            ]
            loop = AgentLoop(
                client,
                project_root=root,
                allow_terminal=True,
                approve=lambda command, cwd: True,
                temporary=True,
            )
            result = loop.run("What files are here?")

        self.assertEqual(result.answer, "Done; the project has a.txt.")
        self.assertEqual(result.conversation_id, "7")
        self.assertEqual(result.steps, 2)
        self.assertEqual(len(result.tool_calls), 1)
        self.assertEqual(result.tool_calls[0].command, "ls")
        self.assertEqual(result.tool_calls[0].exit_code, 0)
        self.assertIn("a.txt", result.tool_calls[0].stdout)
        self.assertFalse(result.max_steps_reached)
        # temporary only on the first (conversation-creating) message
        first = client.chat_stream.call_args_list[0]
        second = client.chat_stream.call_args_list[1]
        self.assertTrue(first.kwargs["temporary"])
        self.assertFalse(second.kwargs["temporary"])
        # tool result fed back as a user message with protocol re-appended
        self.assertIn("a.txt", second.args[0])

    def test_denied_command_is_not_executed_and_reported_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            client = MagicMock()
            client.chat_stream.side_effect = [
                _response('{"deepbrid_tool":"terminal","command":"ls"}'),
                _response("ok, no command."),
            ]
            loop = AgentLoop(client, project_root=Path(tmp), approve=lambda command, cwd: False)
            result = loop.run("list files")
        self.assertEqual(result.tool_calls, [])
        self.assertEqual(result.answer, "ok, no command.")

    def test_malformed_protocol_retries_then_returns(self) -> None:
        client = MagicMock()
        client.chat_stream.side_effect = [
            _response('{"deepbrid_tool":"terminal","command":"ls","extra":1}'),
            _response("final answer without tool"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            loop = AgentLoop(client, project_root=Path(tmp), approve=lambda c, d: True, max_protocol_retries=2)
            result = loop.run("hi")
        self.assertEqual(result.answer, "final answer without tool")
        self.assertEqual(result.protocol_retries, 1)

    def test_max_steps_bound(self) -> None:
        client = MagicMock()
        client.chat_stream.return_value = _response('{"deepbrid_tool":"terminal","command":"ls"}')
        with tempfile.TemporaryDirectory() as tmp:
            loop = AgentLoop(client, project_root=Path(tmp), approve=lambda c, d: True, max_steps=2, max_terminal_calls=99)
            result = loop.run("loop")
        self.assertTrue(result.max_steps_reached)
        self.assertEqual(result.steps, 2)

    def test_no_tools_returns_plain_answer(self) -> None:
        client = MagicMock()
        client.chat_stream.return_value = _response("just text")
        loop = AgentLoop(client, allow_terminal=False, temporary=True)
        result = loop.run("hello")
        self.assertEqual(result.answer, "just text")
        self.assertEqual(result.tool_calls, [])


class TerminalCommandResultShapeTests(unittest.TestCase):
    def test_result_fields(self) -> None:
        r = TerminalCommandResult("ls", Path("."), 0, "out", "err")
        self.assertEqual((r.command, r.exit_code, r.stdout, r.stderr), ("ls", 0, "out", "err"))


if __name__ == "__main__":
    unittest.main()
