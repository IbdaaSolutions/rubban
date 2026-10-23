"""Spikes H1 to H3 (011 research R4 to R6): thread addresses, the title marker, launch env in Bash.

Run with: uv run pytest -m host tests/host/test_spike_ticket_names.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from tests.host import claude_probe as cp

pytestmark = pytest.mark.skipif(
    shutil.which("claude") is None or shutil.which("tmux") is None,
    reason="claude or tmux not installed",
)

SOCKET = f"rubban-spike-{os.getpid()}"


def _tmux(*args: str) -> str:
    r = subprocess.run(["tmux", "-L", SOCKET, *args], capture_output=True, text=True, check=False)
    return r.stdout


def _start(repo: Path, name: str, log: Path) -> None:
    """An interactive session in its own tmux session, as Rubban starts one."""
    argv = ["claude", "--model=haiku", f"--name={name}", f"--settings={cp.settings(log)}"]
    _tmux("new-session", "-d", "-s", name, "-c", str(repo), "-x", "200", "-y", "50", *argv)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if any(e["hook_event_name"] == "SessionStart" for e in cp.events(log)):
            return
        screen = _tmux("capture-pane", "-p", "-t", name)
        if "trust this folder" in screen:  # a fresh throwaway folder; "No, exit" is preselected
            _tmux("send-keys", "-t", name, "Down")
            time.sleep(0.3)
            _tmux("send-keys", "-t", name, "Enter")
        time.sleep(1)
    raise AssertionError(f"{name} did not start:\n{_tmux('capture-pane', '-p', '-t', name)}")


def _replies(log: Path) -> list[str]:
    return [str(e.get("last_assistant_message", "")) for e in cp.events(log)
            if e["hook_event_name"] == "Stop"]  # fmt: skip


def test_h1_two_sessions_in_one_folder_are_addressed_apart(tmp_path: Path) -> None:
    repo = cp.git_repo(tmp_path / "repo")
    log1, log2 = tmp_path / "one.jsonl", tmp_path / "two.jsonl"
    try:
        with cp.purged(repo):
            _start(repo, "RB-1-api", log1)
            _start(repo, "RB-2-api", log2)
            out = cp.run(
                tmp_path,
                "--allowedTools=ListAgents,SendMessage",
                "Call ListAgents and print every agent name you see, one per line. Then use "
                "SendMessage to send exactly this text to the agent named RB-2-api: "
                "'Reply with the single word PLUM-2.' Do not message anyone else.",
            )
            assert "RB-1-api" in out and "RB-2-api" in out, out
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline and not _replies(log2):
                time.sleep(2)
        assert any("PLUM-2" in r for r in _replies(log2)), _replies(log2)
        assert not any("PLUM-2" in r for r in _replies(log1)), _replies(log1)
    finally:
        _tmux("kill-server")


def test_h2_title_marker_is_the_last_line_of_the_stop_reply(tmp_path: Path) -> None:
    repo = cp.git_repo(tmp_path / "repo")
    log = tmp_path / "hooks.jsonl"
    rule = tmp_path / "ticket.md"  # the wording of launch/ticket_template.md's title rule
    rule.write_text(
        "The title line is data that Rubban reads, not text shown in a terminal: write it in "
        "plain Unicode exactly as the words are spelled, in the user's language, never through "
        "any display helper or script, and never ask permission for it.\n",
        "utf-8",
    )
    with cp.purged(repo):
        cp.run(repo, f"--settings={cp.settings(log)}", f"--append-system-prompt-file={rule}",
               "Say hello in one short sentence. Then end your reply with one line, alone, "
               "exactly: [[title: اختبار العنوان]]")  # fmt: skip
    reply = _replies(log)[-1]
    lines = [line for line in reply.splitlines() if line.strip()]
    assert lines[-1].strip() == "[[title: اختبار العنوان]]", reply


def test_h3_the_bash_tool_sees_the_launch_environment(tmp_path: Path) -> None:
    repo = cp.git_repo(tmp_path / "repo")
    env = os.environ | {"RUBBAN_SPIKE_LAUNCH": "launch-7f3"}
    with cp.purged(repo):
        r = subprocess.run(
            ["claude", "-p", "--model=haiku", "--allowedTools=Bash(printenv:*)",
             "Run the shell command `printenv RUBBAN_SPIKE_LAUNCH` and print its output only."],
            cwd=repo, env=env, capture_output=True, text=True, timeout=180,
            stdin=subprocess.DEVNULL,
        )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert "launch-7f3" in r.stdout, json.dumps(r.stdout)
