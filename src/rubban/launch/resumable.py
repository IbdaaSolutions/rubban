"""Can a stopped conversation be resumed? A labelled candidate signal (research R6, F13, S6).

Claude Code keeps each conversation at a documented place:
``<config>/projects/<real path of its folder, every non-alphanumeric as "->/<session id>.jsonl``.
Rubban only ``stat``s that path and checks it is readable — it never opens or reads a transcript
(Constitution I, VII: the layout is unstable, so this stays isolated and degrades to "unknown").
"available" is not a promise: an existing file may still be one Claude Code cannot resume, so a
resume that fails is recorded and shown as failed (SC-007).
"""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from rubban import versioncheck
from rubban.launch.argv import copy_folder
from rubban.store import repo

_MANGLE = re.compile(r"[^A-Za-z0-9]")


@dataclass(frozen=True)
class Resumable:
    value: str  # "available" | "no" | "unknown"
    reason: str | None  # for "no": never_bound | expired | version | failed


def claude_home() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def transcript_path(folder: Path, session_id: str, home: Path | None = None) -> Path:
    real = os.path.realpath(folder)  # Claude Code records the real path (measured S6)
    return (home or claude_home()) / "projects" / _MANGLE.sub("-", real) / f"{session_id}.jsonl"


def check(c: repo.Conversation, claude_version: tuple[int, ...] | None) -> Resumable:
    if c.claude_session_id is None:
        return Resumable("no", "never_bound")
    if not versioncheck.supports("resume", claude_version):
        return Resumable("no", "version")
    if c.resume_failed:
        return Resumable("no", "failed")
    if not c.folder:
        return Resumable("unknown", None)
    home = claude_home()
    projects = home / "projects"
    if not projects.is_dir() or not os.access(projects, os.R_OK | os.X_OK):
        return Resumable("unknown", None)  # cannot look: never claim either way
    folder = Path(c.folder)
    if c.worktree:  # Claude Code keeps a copy's conversation under the copy's path (S5)
        folder = copy_folder(folder, c.worktree)
    path = transcript_path(folder, c.claude_session_id, home)
    try:
        st = path.stat()
    except FileNotFoundError:
        return Resumable("no", "expired")
    except OSError:
        return Resumable("unknown", None)
    if not stat.S_ISREG(st.st_mode) or st.st_size == 0 or not os.access(path, os.R_OK):
        return Resumable("no", "expired")
    return Resumable("available", None)
