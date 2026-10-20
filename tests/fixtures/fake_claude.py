#!/usr/bin/env python3
"""A stand-in for the ``claude`` CLI in integration tests. No network, no model.

It accepts the flags Rubban passes (``--name``, ``--settings``, ``--remote-control``,
``--model``, and for 002 ``--session-id``, ``--resume``, ``--fork-session``,
``--permission-mode``, ``--append-system-prompt-file``, ``--add-dir``, ``--worktree``), prints a
Remote Control banner in the measured format (research E17), and runs the hook commands from
``--settings`` with payloads shaped like the real ones (research E4), following a script:

  FAKE_CLAUDE_SCRIPT="start,prompt,tool,stop"   comma-separated steps, "sleep:0.2" allowed
  FAKE_CLAUDE_INPUT_LOG=/path                    raw bytes typed into the session are appended
  FAKE_CLAUDE_ARGV_LOG=/path                     each launch appends its argv as one JSON line

Steps: start, prompt, message, tool_start, tool_end, permission, permission_denied, notify:<type>,
stop, fail, end, crash, exit, clear (a new conversation in the same session: SessionStart with a
new ``session_id`` and ``source`` "clear"), plan (writes a plan file into the ``plansDirectory``
from ``--settings``). After the script the process idles, echoing input to the log.
It also answers ``--version`` and ``auth status --json`` like the real CLI.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

VERSION = os.environ.get("FAKE_CLAUDE_VERSION", "2.1.304")
PROMPT = "\u276f "  # Claude Code's input box marker: text sent from the board lands after it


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
        resume = _flag(argv, "--resume")
        fixed = _flag(argv, "--session-id")
        if resume and "--fork-session" not in argv:
            self.session_id = resume
        else:
            self.session_id = fixed or str(uuid.uuid4())
        self.source = "resume" if resume else "startup"
        self.mode = _flag(argv, "--permission-mode") or "default"
        self.cwd = os.getcwd()
        worktree = _flag(argv, "--worktree")
        if worktree:  # Claude Code's own copy inside the repo (research F9)
            copy = Path(self.cwd) / ".claude" / "worktrees" / worktree
            copy.mkdir(parents=True, exist_ok=True)
            os.chdir(copy)
            self.cwd = str(copy)
        self.prompt_id: str | None = None
        self.plans = 0
        self._keep_transcript()

    def _keep_transcript(self) -> None:
        """Like Claude Code, keep the conversation at its documented place (research F13), so
        Rubban's resumability check finds it. Only under an explicit CLAUDE_CONFIG_DIR: the
        stand-in never writes into the user's own ~/.claude."""
        home = os.environ.get("CLAUDE_CONFIG_DIR")
        if not home or os.environ.get("FAKE_CLAUDE_NO_TRANSCRIPT"):  # a test controls it
            return
        mangled = re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(self.cwd))
        path = Path(home) / "projects" / mangled / f"{self.session_id}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "stand-in", "name": self.name}) + "\n")

    def base(self, event: str) -> dict[str, object]:
        return {
            "session_id": self.session_id,
            "transcript_path": f"/nonexistent/{self.session_id}.jsonl",
            "cwd": self.cwd,
            "hook_event_name": event,
            "permission_mode": self.mode,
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
            extra: dict[str, object] = {"source": self.source, "model": "claude-test"}
            if self.name:
                extra["session_title"] = self.name
            self.fire("SessionStart", extra)
        elif s == "clear":
            self.session_id = str(uuid.uuid4())
            self._keep_transcript()
            extra = {"source": "clear", "model": "claude-test"}
            if self.name:
                extra["session_title"] = self.name
            self.fire("SessionStart", extra)
        elif s == "plan":
            folder = self.settings.get("plansDirectory")
            if isinstance(folder, str):
                self.plans += 1
                Path(folder).mkdir(parents=True, exist_ok=True)
                (Path(folder) / f"plan-{self.plans}.md").write_text(
                    f"# Plan {self.plans}\n\n1. Change the thing.\n", encoding="utf-8"
                )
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
        log_argv = os.environ.get("FAKE_CLAUDE_ARGV_LOG")
        if log_argv:
            with open(log_argv, "a", encoding="utf-8") as f:
                f.write(json.dumps({"argv": self.argv, "cwd": self.cwd}) + "\n")
        # The top of a real session's scrollback: Claude Code's welcome box (002 research F-rc).
        print(f" \u2590\u259b\u2588\u2588\u2588\u259c\u258c   Claude Code v{VERSION}", flush=True)
        if any(a == "--remote-control" or a.startswith("--remote-control=") for a in self.argv):
            print(
                "  /remote-control is active · Continue here, on your phone, or at "
                f"https://claude.ai/code/session_{uuid.uuid4().hex[:24]}",
                flush=True,
            )
        print(f"fake-claude {VERSION} ready name={self.name}", flush=True)
        for s in filter(None, os.environ.get("FAKE_CLAUDE_SCRIPT", "start").split(",")):
            self.step(s.strip())
        if os.environ.get("FAKE_CLAUDE_REPLY"):
            print(PROMPT, end="", flush=True)  # an idle session's input box (demo stand-in)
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
            if os.environ.get("FAKE_CLAUDE_REPLY") and (b"\r" in chunk or b"\n" in chunk):
                # The demo's stand-in: a submitted message gets one turn and a canned reply,
                # then Claude Code's input box marker again (the board's guard looks for it).
                self.step("prompt")
                time.sleep(1.0)
                reply = f"(Demo {self.name}) Received your message."
                print(f"\n{reply}", flush=True)
                self.fire("Stop", {"last_assistant_message": reply, "stop_hook_active": False})
                print(PROMPT, end="", flush=True)


def main(argv: list[str]) -> int:
    if argv[:1] == ["--version"]:
        print(f"{VERSION} (Claude Code)")
        return 0
    if argv[:1] == ["agents"]:  # `claude agents --json` (research F11): no other sessions
        print(os.environ.get("FAKE_CLAUDE_AGENTS", "[]"))
        return 0
    if argv[:2] == ["auth", "status"]:
        logged = os.environ.get("FAKE_CLAUDE_LOGGED_IN", "1") == "1"
        print(json.dumps({"loggedIn": logged, "authMethod": "claude.ai", "email": "t@example.com"}))
        return 0
    Session(argv).run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
