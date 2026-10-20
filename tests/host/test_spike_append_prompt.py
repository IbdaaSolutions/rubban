"""Spike S4 (research F5, R8): --append-system-prompt-file and --add-dir reach the session.

Run with: uv run pytest -m host tests/host/test_spike_append_prompt.py
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.host import claude_probe as cp

pytestmark = pytest.mark.skipif(shutil.which("claude") is None, reason="claude not installed")


def test_brief_file_and_docs_folder(tmp_path: Path) -> None:
    repo = cp.git_repo(tmp_path / "repo")
    brief = tmp_path / "brief"
    (brief / "docs").mkdir(parents=True)
    (brief / "instructions.md").write_text("End every reply with the token BRIEFTOKEN-7.\n")
    (brief / "docs" / "glossary.md").write_text("The project codename is MARIGOLD.\n")
    with cp.purged(repo):
        out = cp.run(repo, f"--append-system-prompt-file={brief / 'instructions.md'}",
                     f"--add-dir={brief / 'docs'}",
                     f"Read glossary.md in {brief / 'docs'} and tell me the codename.")  # fmt: skip
    assert "MARIGOLD" in out
    assert "BRIEFTOKEN-7" in out
