"""Spike S5 (research F9, R12): --worktree with --session-id and --name, then resume in it.

Run with: uv run pytest -m host tests/host/test_spike_worktree.py
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tests.host import claude_probe as cp

pytestmark = pytest.mark.skipif(shutil.which("claude") is None, reason="claude not installed")


def test_worktree_conversation_and_resume(tmp_path: Path) -> None:
    repo = cp.git_repo(tmp_path / "repo")
    copy, log, sid = repo / ".claude" / "worktrees" / "spk", tmp_path / "hooks.jsonl", cp.new_id()
    try:
        with cp.purged(repo, copy):
            cp.run(repo, "--worktree=spk", f"--session-id={sid}", "--name=repo-spk",
                   f"--settings={cp.settings(log)}", "Remember KIWI. Reply ok.")  # fmt: skip
            out = cp.run(repo, "--worktree=spk", f"--resume={sid}",
                         f"--settings={cp.settings(log)}", "Which word? Word only.")  # fmt: skip
        assert "KIWI" in out.upper()
        starts = [e for e in cp.events(log) if e["hook_event_name"] == "SessionStart"]
        assert {Path(str(e["cwd"])).resolve() for e in starts} == {copy.resolve()}
        assert [e["source"] for e in starts] == ["startup", "resume"]
        assert {e.get("session_title") for e in starts} == {"repo-spk"}
    finally:
        subprocess.run(["git", "-C", str(repo), "worktree", "remove", "-f", "-f", str(copy)],
                       capture_output=True, check=False)  # fmt: skip
