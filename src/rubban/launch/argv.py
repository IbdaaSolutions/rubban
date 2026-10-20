"""The exact ``claude`` command line Rubban runs (research R1, R3, R9; Constitution I, IV).

Only documented flags, the unmodified binary, and never a permission-bypass option: there is no
code path here that can add one (tests/unit/test_argv_builder.py checks every combination).
Values are attached with ``=`` so a name can never be read as another flag.
"""

from __future__ import annotations

import shutil
from pathlib import Path

LEAD_NAME = "lead"
REMOTE_CONTROL_FLAG = "--remote-control"
REMOTE_CONTROL_NAME_MAX = 80


def remote_control_name_problem(name: str) -> str | None:
    """Why ``name`` cannot title a Remote Control session, or None. It is the session's title on
    claude.ai and in the Claude app (docs: remote-control, session names), typed after
    ``/remote-control`` or passed with ``--remote-control=``: one line of printable text."""
    clean = name.strip()
    if not clean:
        return "rc_name_empty"
    if len(clean) > REMOTE_CONTROL_NAME_MAX:
        return "rc_name_too_long"
    if not clean.isprintable():
        return "rc_name_invalid"  # newlines, tabs, control and other invisible characters
    if clean.startswith("-"):
        return "rc_name_invalid"  # never looks like an option (it is attached with "=" anyway)
    return None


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
    remote_control: bool | str = False,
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
        f"--settings={settings_file}",  # Rubban's hooks + inheritance exclusions, nothing else
    ]
    if remote_control:  # the owner's opt-in only (D-27)
        # Claude's own remote access (research E17), titled with the name chosen for this launch
        # or the session's own name. ``--name`` stays the member: it is the messaging address.
        # A blank title is no title: never an empty ``--remote-control=``.
        title = (remote_control.strip() if isinstance(remote_control, str) else "") or name
        argv.append(f"{REMOTE_CONTROL_FLAG}={title}")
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
