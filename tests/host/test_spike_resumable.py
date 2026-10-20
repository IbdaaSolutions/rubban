"""Spike S6 (research F13, R6): the transcript path Rubban computes is the one Claude Code writes.

Run with: uv run pytest -m host tests/host/test_spike_resumable.py
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import pytest

from tests.host import claude_probe as cp

pytestmark = pytest.mark.skipif(shutil.which("claude") is None, reason="claude not installed")


def _expected(cwd: Path, sid: str) -> Path:
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return base / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(cwd.resolve())) / f"{sid}.jsonl"


def test_transcript_path_matches_for_new_resumed_and_forked(tmp_path: Path) -> None:
    repo, log, sid, fid = (
        cp.git_repo(tmp_path / "repo"),
        tmp_path / "h.jsonl",
        cp.new_id(),
        cp.new_id(),
    )
    with cp.purged(repo):
        cp.run(repo, f"--session-id={sid}", f"--settings={cp.settings(log)}", "Reply ok")
        cp.run(repo, f"--resume={sid}", f"--settings={cp.settings(log)}", "Reply ok")
        cp.run(repo, f"--resume={sid}", "--fork-session", f"--session-id={fid}", "Reply ok")
        for s in (sid, fid):
            p = _expected(repo, s)
            assert p.is_file() and p.stat().st_size > 0, p
        reported = {Path(str(e["transcript_path"])) for e in cp.events(log)}
        assert reported == {_expected(repo, sid)}
    assert not _expected(repo, sid).exists()  # deleted (purged) → not resumable
