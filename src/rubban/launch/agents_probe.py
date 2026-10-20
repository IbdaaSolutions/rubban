"""Optional: does a Claude Code session Rubban did not start work in this folder? (research R15)

Reads ``claude agents --json --cwd <folder>`` (documented as the supported way to read session
state from outside, research F11). It only ever *adds* a warning before a start: any failure,
timeout or unexpected output yields ``None`` ("cannot tell"), never "free" (Constitution V).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from rubban import versioncheck

TIMEOUT = 5.0


def others_working(
    folder: Path, claude_version: tuple[int, ...] | None, known_session_ids: set[str]
) -> bool | None:
    """True when a live session outside ``known_session_ids`` runs in ``folder``; None when
    it cannot be told. Never False on failure."""
    if not versioncheck.supports("agents_json", claude_version):
        return None
    exe = shutil.which("claude")
    if exe is None:
        return None
    try:
        r = subprocess.run(  # noqa: S603 — fixed argv, no shell
            [exe, "agents", "--json", "--cwd", str(folder)],
            capture_output=True, text=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL,
        )  # fmt: skip
    except subprocess.TimeoutExpired, OSError:
        return None
    if r.returncode != 0:
        return None
    try:
        data: object = json.loads(r.stdout)
    except ValueError:
        return None
    if not isinstance(data, list):
        return None
    real = os.path.realpath(folder)
    for entry in data:  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(entry, dict):
            return None
        cwd, sid = entry.get("cwd"), entry.get("sessionId")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        # An entry without a session id there is not one of Rubban's: someone else's.
        if isinstance(cwd, str) and os.path.realpath(cwd) == real and sid not in known_session_ids:
            return True
    return False
