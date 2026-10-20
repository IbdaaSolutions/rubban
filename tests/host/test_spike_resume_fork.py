"""Spike S1 (research F1, F2, F12, R1): fixed session id, resume, fork with a fixed new id.

Run with: uv run pytest -m host tests/host/test_spike_resume_fork.py
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.host import claude_probe as cp

pytestmark = pytest.mark.skipif(shutil.which("claude") is None, reason="claude not installed")


def test_session_id_resume_and_fork(tmp_path: Path) -> None:
    repo, log = cp.git_repo(tmp_path / "repo"), tmp_path / "hooks.jsonl"
    sid, fid = cp.new_id(), cp.new_id()
    with cp.purged(repo):
        cp.run(repo, f"--session-id={sid}", "--name=probe", f"--settings={cp.settings(log)}",
               "Remember the word PINEAPPLE. Reply only: ok")  # fmt: skip
        out = cp.run(repo, f"--resume={sid}", f"--settings={cp.settings(log)}",
                     "What word did I ask you to remember? Word only.")  # fmt: skip
        assert "PINEAPPLE" in out.upper()
        cp.run(repo, f"--resume={sid}", "--fork-session", f"--session-id={fid}",
               f"--settings={cp.settings(log)}", "Reply ok")  # fmt: skip
    starts = [e for e in cp.events(log) if e["hook_event_name"] == "SessionStart"]
    assert [(e["session_id"], e["source"]) for e in starts] == [
        (sid, "startup"),
        (sid, "resume"),
        (fid, "fork"),
    ]
    assert all(e.get("session_title") == "probe" for e in starts)  # the name survives resume
