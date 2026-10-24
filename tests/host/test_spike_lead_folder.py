"""Spikes H1 to H3 (012 research R2, R3, R6): a lead running in a folder the owner chose.

H1: the lead follows the folder's own CLAUDE.md and the roster appended at launch.
H2: whether ``plansDirectory`` accepts an absolute Rubban folder given with ``--add-dir``.
H3: a start, one turn and a stop leave the chosen folder exactly as it was.

Run with: uv run pytest -m host tests/host/test_spike_lead_folder.py -s
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.host import claude_probe as cp

pytestmark = pytest.mark.skipif(shutil.which("claude") is None, reason="claude not installed")

PLAN_PROMPT = "Plan (do not implement) creating notes.txt here. Two bullets. Write your plan file."


def _chosen_folder(root: Path) -> Path:
    """A project root with its own CLAUDE.md, as an owner would pick for a lead."""
    folder = cp.git_repo(root / "project-root")
    (folder / "CLAUDE.md").write_text("End every reply with the token FOLDERTOKEN-3.\n")
    return folder


def _tree(folder: Path) -> dict[str, tuple[bytes, int]]:
    """Every entry under ``folder`` (git's own objects aside) with its content and mtime."""
    return {
        str(p.relative_to(folder)): (p.read_bytes() if p.is_file() else b"", p.stat().st_mtime_ns)
        for p in sorted(folder.rglob("*"))
        if ".git" not in p.relative_to(folder).parts
    }


def _roster(tmp_path: Path) -> Path:
    prompt = tmp_path / "launch" / "lead.prompt.md"
    prompt.parent.mkdir()
    prompt.write_text("Roster: member api. End every reply with the token ROSTERTOKEN-9.\n")
    return prompt


def test_h1_lead_follows_folder_claude_md_and_appended_roster(tmp_path: Path) -> None:
    folder = _chosen_folder(tmp_path)
    prompt = _roster(tmp_path)
    with cp.purged(folder):
        out = cp.run(
            folder,
            f"--append-system-prompt-file={prompt}",
            "Reply with one short sentence, then follow every instruction you were given.",
        )
    assert "FOLDERTOKEN-3" in out
    assert "ROSTERTOKEN-9" in out


def test_h2_plans_directory_with_an_added_rubban_folder(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = _chosen_folder(tmp_path)
    plans = tmp_path / "rubban-plans" / "launch-x"
    plans.mkdir(parents=True)
    log = tmp_path / "hooks.jsonl"
    before = _tree(folder)
    with cp.purged(folder):
        settings = cp.settings(log, plansDirectory=str(plans))
        cp.run(
            folder,
            "--permission-mode=plan",
            f"--add-dir={plans.parent}",
            f"--settings={settings}",
            PLAN_PROMPT,
        )
    written = sorted(p.name for p in plans.glob("*.md"))
    fallback = []
    for e in cp.events(log):  # tidy the fallback location this probe may have written to
        tool_input = e.get("tool_input")
        if e.get("tool_name") == "Write" and isinstance(tool_input, dict):
            target = Path(str(tool_input.get("file_path", "")))  # pyright: ignore[reportUnknownMemberType]
            if target.parent == Path.home() / ".claude" / "plans":
                fallback.append(target.name)
                target.unlink(missing_ok=True)
    with capsys.disabled():
        print(
            f"\nH2 plans in the Rubban folder: {written or 'none'}; fallback: {fallback or 'none'}"
        )
    assert _tree(folder) == before, "a plan turn changed the chosen folder"


def test_h3_a_lead_turn_leaves_the_chosen_folder_unchanged(tmp_path: Path) -> None:
    folder = _chosen_folder(tmp_path)
    prompt = _roster(tmp_path)
    log = tmp_path / "hooks.jsonl"
    before = _tree(folder)
    with cp.purged(folder):
        cp.run(folder, f"--append-system-prompt-file={prompt}", f"--settings={cp.settings(log)}",
               "Reply with one short sentence.")  # fmt: skip
    assert _tree(folder) == before
    assert any(e["hook_event_name"] == "Stop" for e in cp.events(log))
