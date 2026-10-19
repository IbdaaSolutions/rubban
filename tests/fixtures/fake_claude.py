#!/usr/bin/env python3
"""A stand-in for the ``claude`` CLI in integration tests. No network, no model.

It accepts the flags Rubban passes (``--name``, ``--settings``, ``--remote-control``,
``--model``), prints a Remote Control banner in the measured format (research E17), and runs
the hook commands from ``--settings`` with payloads shaped like the real ones (research E4),
following a script:

  FAKE_CLAUDE_SCRIPT="start,prompt,tool,stop"   comma-separated steps, "sleep:0.2" allowed
  FAKE_CLAUDE_INPUT_LOG=/path                    raw bytes typed into the session are appended

Steps: start, prompt, message, tool_start, tool_end, permission, permission_denied, notify:<type>,
stop, fail, end, crash, exit. After the script the process idles, echoing input to the log.
It also answers ``--version`` and ``auth status --json`` like the real CLI.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

VERSION = os.environ.get("FAKE_CLAUDE_VERSION", "2.1.303")


def _settings(argv: list[str]) -> dict[str, object]:
    raw = _flag(argv, "--settings")
    if raw is None:
        return {}
    text = Path(raw).read_text(encoding="utf-8") if not raw.lstrip().startswith("{") else raw
    data: dict[str, object] = json.loads(text)
    return data


def _flag(argv: list[str], name: str) -> str | None:
    """Both ``--name value`` and ``--name=value``, like the real CLI (research E24)."""
    for i, a in enumerate(argv):
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
        if a == name and i + 1 < len(argv):
            return argv[i + 1]
    return None


class Session:
    def __init__(self, argv: list[str]) -> None:
        self.argv = argv
        self.name = _flag(argv, "--name")
        self.settings = _settings(argv)
        self.session_id = str(uuid.uuid4())
        self.cwd = os.getcwd()
        self.prompt_id: str | None = None

    def base(self, event: str) -> dict[str, object]:
        return {
            "session_id": self.session_id,
            "transcript_path": f"/nonexistent/{self.session_id}.jsonl",
            "cwd": self.cwd,
            "hook_event_name": event,
            "permission_mode": "default",
        }

    def fire(self, event: str, extra: dict[str, object] | None = None) -> None:
        payload = self.base(event) | (extra or {})
        hooks = self.settings.get("hooks", {})
        assert isinstance(hooks, dict)
        for matcher in hooks.get(event, []):  # pyright: ignore[reportUnknownVariableType]
            for h in matcher.get("hooks", []):  # pyright: ignore[reportUnknownVariableType, reportUnknownMemberType]
                if h.get("type") != "command":  # pyright: ignore[reportUnknownMemberType]
                    continue
                proc = subprocess.Popen(h["command"], shell=True, stdin=subprocess.PIPE)
                assert proc.stdin is not None
                proc.stdin.write(json.dumps(payload).encode())
                proc.stdin.close()
                if not h.get("async"):  # pyright: ignore[reportUnknownMemberType]
                    proc.wait()

    def step(self, s: str) -> None:
        if s.startswith("sleep:"):
            time.sleep(float(s.split(":", 1)[1]))
        elif s == "start":
            extra: dict[str, object] = {"source": "startup", "model": "claude-test"}
            if self.name:
                extra["session_title"] = self.name
            self.fire("SessionStart", extra)
        elif s in ("prompt", "message"):
            self.prompt_id = str(uuid.uuid4())
            text = (
                '<cross-session-message from="uds:/tmp/test.sock">hello</cross-session-message>'
                if s == "message"
                else "do the thing"
            )
            extra = {"prompt": text, "prompt_id": self.prompt_id}
            if self.name:
                extra["session_title"] = self.name
            self.fire("UserPromptSubmit", extra)
        elif s == "tool_start":
            self.fire("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "ls"}})
        elif s == "tool_end":
            self.fire(
                "PostToolUse",
                {"tool_name": "Bash", "tool_input": {"command": "ls"}, "tool_response": {"ok": 1}},
            )
        elif s == "permission":
            self.fire("PermissionRequest", {"tool_name": "Bash", "tool_input": {"command": "x"}})
            self.fire(
                "Notification",
                {"message": "needs permission", "notification_type": "permission_prompt"},
            )
        elif s == "permission_denied":
            self.fire("PermissionDenied", {"tool_name": "Bash"})
        elif s.startswith("notify:"):
            self.fire("Notification", {"message": "n", "notification_type": s.split(":", 1)[1]})
        elif s == "stop":
            self.fire(
                "Stop", {"last_assistant_message": "secret reply text", "stop_hook_active": False}
            )
        elif s == "fail":
            self.fire("StopFailure", {"error": "api_error"})
        elif s == "end":
            self.fire("SessionEnd", {"reason": "other"})
        elif s == "crash":
            os._exit(1)
        elif s == "exit":
            self.fire("SessionEnd", {"reason": "prompt_input_exit"})
            sys.exit(0)

    def run(self) -> None:
        if any(a == "--remote-control" or a.startswith("--remote-control=") for a in self.argv):
            print(
                "  /remote-control is active · Continue here, on your phone, or at "
                f"https://claude.ai/code/session_{uuid.uuid4().hex[:24]}",
                flush=True,
            )
        print(f"fake-claude {VERSION} ready name={self.name}", flush=True)
        for s in filter(None, os.environ.get("FAKE_CLAUDE_SCRIPT", "start").split(",")):
            self.step(s.strip())
        log = os.environ.get("FAKE_CLAUDE_INPUT_LOG")
        fd = sys.stdin.fileno()
        while True:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                chunk = b""
            if not chunk:
                time.sleep(3600)
                continue
            if log:
                with open(log, "ab") as f:
                    f.write(chunk)


def main(argv: list[str]) -> int:
    if argv[:1] == ["--version"]:
        print(f"{VERSION} (Claude Code)")
        return 0
    if argv[:2] == ["auth", "status"]:
        logged = os.environ.get("FAKE_CLAUDE_LOGGED_IN", "1") == "1"
        print(json.dumps({"loggedIn": logged, "authMethod": "claude.ai", "email": "t@example.com"}))
        return 0
    Session(argv).run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
