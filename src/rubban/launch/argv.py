"""The exact ``claude`` command line Rubban runs (research R1, R3, R9; Constitution I, IV).

Only documented flags, the unmodified binary, and never a permission-bypass option: there is no
code path here that can add one (tests/unit/test_argv_builder.py checks every combination).
Values are attached with ``=`` so a name can never be read as another flag.
"""

from __future__ import annotations

import shutil
from pathlib import Path

LEAD_NAME = "lead"


WORKTREES = Path(".claude") / "worktrees"  # where Claude Code makes its copies (research F9)


def copy_folder(member_folder: Path, slug: str) -> Path:
    """Where Claude Code creates (or reuses) the copy ``slug`` inside a member (F9). Rubban
    never creates, cleans or deletes anything there (Constitution II v1.5.0)."""
    return member_folder / WORKTREES / slug


class ClaudeMissingError(RuntimeError):
    pass


def claude_executable() -> str:
    exe = shutil.which("claude")
    if exe is None:
        raise ClaudeMissingError
    return exe


def build(
    *,
    name: str,
    settings_file: Path,
    model: str | None = None,
    session_id: str | None = None,
    resume: str | None = None,
    fork: bool = False,
    plan: bool = False,
    brief_file: Path | None = None,
    brief_docs: Path | None = None,
    worktree: str | None = None,
) -> list[str]:
    """New: ``session_id``. Resume: ``resume``. Branch: ``resume`` + ``fork`` + ``session_id``
    (research R1, measured S1). ``plan`` is the only permission mode this module can express."""
    if fork and not (resume and session_id):
        raise ValueError("fork_needs_resume_and_session_id")
    if resume and session_id and not fork:
        raise ValueError("resume_and_session_id_need_fork")
    argv = [
        claude_executable(),
        f"--name={name}",  # display name and cross-session messaging address
        f"--remote-control={name}",  # Claude's own remote access (research E17)
        f"--settings={settings_file}",  # Rubban's hooks + inheritance exclusions, nothing else
    ]
    if model:
        argv.append(f"--model={model}")
    if resume:
        argv.append(f"--resume={resume}")
    if fork:
        argv.append("--fork-session")
    if session_id:
        argv.append(f"--session-id={session_id}")
    if plan:
        argv.append("--permission-mode=plan")
    if brief_file:
        argv.append(f"--append-system-prompt-file={brief_file}")  # the project brief (S4)
    if brief_docs:
        argv.append(f"--add-dir={brief_docs}")
    if worktree:
        argv.append(f"--worktree={worktree}")  # Claude Code's own copy, behind the opt-in (S5)
    return argv
