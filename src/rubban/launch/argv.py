"""The exact ``claude`` command line Rubban runs (research R1, R3, R9; Constitution I, IV).

Only documented flags, the unmodified binary, and never a permission-bypass option: there is no
code path here that can add one (tests/unit/test_argv_builder.py checks every combination).
Values are attached with ``=`` so a name can never be read as another flag.
"""

from __future__ import annotations

import shutil
from pathlib import Path

LEAD_NAME = "lead"


class ClaudeMissingError(RuntimeError):
    pass


def claude_executable() -> str:
    exe = shutil.which("claude")
    if exe is None:
        raise ClaudeMissingError
    return exe


def build(*, name: str, settings_file: Path, model: str | None = None) -> list[str]:
    argv = [
        claude_executable(),
        f"--name={name}",  # display name and cross-session messaging address
        f"--remote-control={name}",  # Claude's own remote access (research E17)
        f"--settings={settings_file}",  # Rubban's hooks + inheritance exclusions, nothing else
    ]
    if model:
        argv.append(f"--model={model}")
    return argv
