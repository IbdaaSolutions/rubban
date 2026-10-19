"""FR-025 / research E10 on the real CLI: Rubban's --settings hooks run alongside a project's own.

Host-only (marked `host`): runs the user's signed-in `claude -p` once in a throwaway folder.
Run with: uv run pytest -m host
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(shutil.which("claude") is None, reason="claude not installed")
def test_project_and_rubban_hooks_both_fire(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    project_log, rubban_log = tmp_path / "project.log", tmp_path / "rubban.log"
    (proj / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": f"echo project >> {project_log}"}]}]}})
    )  # fmt: skip
    hook = {"type": "command", "command": f"echo rubban >> {rubban_log}", "async": True}
    ours = {"hooks": {"Stop": [{"hooks": [hook]}]}}
    r = subprocess.run(
        ["claude", "-p", "--model=haiku", f"--settings={json.dumps(ours)}", "reply ok"],
        cwd=proj, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    import time

    time.sleep(2)  # the async hook finishes after the turn
    assert project_log.read_text().strip() == "project"
    assert rubban_log.read_text().strip() == "rubban"
