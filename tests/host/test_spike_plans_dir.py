"""Spike S3 (research F7, R7): plansDirectory must resolve inside the project root.

It works for the lead, whose folder Rubban owns; for a member it would have to point inside the
member's repo (Constitution II), so members' plan files are not captured.
Run with: uv run pytest -m host tests/host/test_spike_plans_dir.py
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.host import claude_probe as cp

pytestmark = pytest.mark.skipif(shutil.which("claude") is None, reason="claude not installed")

PROMPT = "Plan (do not implement) creating notes.txt here. Two bullets. Write your plan file."


def test_relative_plans_directory_inside_an_owned_folder(tmp_path: Path) -> None:
    lead = tmp_path / "lead"
    lead.mkdir()
    log = tmp_path / "hooks.jsonl"
    with cp.purged(lead):
        owned = cp.settings(log, plansDirectory="./plans/launch-x")
        cp.run(lead, "--permission-mode=plan", f"--settings={owned}", PROMPT)
    assert list((lead / "plans" / "launch-x").glob("*.md")), "plan file not in plansDirectory"
    modes = {e.get("permission_mode") for e in cp.events(log) if e["hook_event_name"] == "Stop"}
    assert modes == {"plan"}


def test_plans_directory_outside_the_project_is_ignored(tmp_path: Path) -> None:
    repo = cp.git_repo(tmp_path / "repo")
    outside, log = tmp_path / "rubban-plans", tmp_path / "hooks.jsonl"
    with cp.purged(repo):
        cp.run(repo, "--permission-mode=plan",
               f"--settings={cp.settings(log, plansDirectory=str(outside))}", PROMPT)  # fmt: skip
    assert not outside.exists()
    for e in cp.events(log):  # tidy the fallback location this probe wrote to
        tool_input = e.get("tool_input")
        if e.get("tool_name") == "Write" and isinstance(tool_input, dict):
            target = Path(str(tool_input.get("file_path", "")))  # pyright: ignore[reportUnknownMemberType]
            if target.parent == Path.home() / ".claude" / "plans":
                target.unlink(missing_ok=True)
