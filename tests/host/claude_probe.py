"""Helpers for the 002 spikes (research S1 to S6): run the user's signed-in ``claude -p`` in a
throwaway folder with a hook that logs payloads, then purge Claude Code's state for that folder.

Host-only. Everything happens under pytest's ``tmp_path``; nothing touches a real repo.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

EVENTS = ("SessionStart", "SessionEnd", "UserPromptSubmit", "PreToolUse", "Stop")


def settings(log: Path, **extra: object) -> str:
    hook = {
        "type": "command",
        "command": f"cat >> {shlex.quote(str(log))}; echo >> {shlex.quote(str(log))}",
    }
    return json.dumps({"hooks": {e: [{"hooks": [hook]}] for e in EVENTS}} | extra)


def run(cwd: Path, *args: str) -> str:
    r = subprocess.run(
        ["claude", "-p", "--model=haiku", *args],
        cwd=cwd, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    time.sleep(1.5)  # hooks finish after the turn
    return r.stdout


def events(log: Path) -> list[dict[str, object]]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines() if line.strip()]


def new_id() -> str:
    return str(uuid.uuid7())


def git_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    git = ["git", "-C", str(path), "-c", "user.email=t@example.com", "-c", "user.name=t"]
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    (path / "README.md").write_text("probe\n")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "init"], check=True)
    return path


@contextmanager
def purged(*folders: Path) -> Iterator[None]:
    """Remove Claude Code's transcripts for the throwaway folders afterwards."""
    try:
        yield
    finally:
        for f in folders:
            subprocess.run(["claude", "purge", "-y", str(f)], capture_output=True, check=False)
