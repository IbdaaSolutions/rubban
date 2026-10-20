"""Spike S2 (research F3): a resume runs the hooks of a freshly generated --settings.

Run with: uv run pytest -m host tests/host/test_spike_resume_settings.py
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.host import claude_probe as cp

pytestmark = pytest.mark.skipif(shutil.which("claude") is None, reason="claude not installed")


def test_resume_uses_the_new_settings_hooks(tmp_path: Path) -> None:
    repo = cp.git_repo(tmp_path / "repo")
    first, second, sid = tmp_path / "first.jsonl", tmp_path / "second.jsonl", cp.new_id()
    with cp.purged(repo):
        cp.run(repo, f"--session-id={sid}", f"--settings={cp.settings(first)}", "Reply ok")
        cp.run(repo, f"--resume={sid}", f"--settings={cp.settings(second)}", "Reply ok")
    assert {e["source"] for e in cp.events(first) if e["hook_event_name"] == "SessionStart"} == {
        "startup"
    }
    assert any(e["hook_event_name"] == "Stop" for e in cp.events(second))
    assert all(e["session_id"] == sid for e in cp.events(second))
