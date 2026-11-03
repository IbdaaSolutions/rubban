"""Tool presence, version gates and sign-in check (research R11, E14; Constitution I, VII).

Minimums are the versions every Rubban behaviour was measured on. They are lowered only after
re-measuring. The sign-in check reads exactly one field, ``loggedIn``, from
``claude auth status``; nothing else from that output is kept, logged or stored.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from enum import StrEnum

MINIMUMS: dict[str, tuple[int, ...]] = {
    "claude": (2, 1, 303),
    "tmux": (3, 6),  # 015: re-measured on Ubuntu 26.04 (tmux 3.6), full suite (research D13)
    "ttyd": (1, 7, 7),
}
OPTIONAL = frozenset({"ttyd"})  # without it the web terminal is unavailable, nothing else

# Claude Code capabilities 002 relies on, each with the version it was measured on (research
# "Spike outcomes", 2026-10-20). An action needing one refuses on an older CLI (FR-083); `rub up`
# itself still needs only MINIMUMS["claude"].
CAPABILITIES: dict[str, tuple[int, ...]] = {
    "session_id_flag": (2, 1, 304),  # --session-id (S1)
    "resume": (2, 1, 304),  # --resume <id> (S1, S2)
    "fork_session": (2, 1, 304),  # --resume … --fork-session --session-id (S1)
    "plan_mode": (2, 1, 304),  # plan mode at launch, plansDirectory (S3)
    "append_prompt_file": (2, 1, 304),  # --append-system-prompt-file, --add-dir (S4)
    "worktree": (2, 1, 304),  # --worktree <slug> (S5)
    "agents_json": (2, 1, 304),  # claude agents --json --cwd (research F11)
    # CLAUDE_CODE_BRIDGE_SESSION_ID in hook commands while Remote Control is connected, so a hook
    # without it means "off" (research F-rc). Older or unknown: a hook's silence says nothing.
    "bridge_env": (2, 1, 304),
    # 006 (research R1, R2, measured 2026-10-21 on 2.1.306): an image named by absolute path in a
    # message is read by the session, and a pasted `/compact` runs as Claude Code's command.
    # Attach and Compact refuse (`too_old`) on an older or unknown CLI.
    "image_path_read": (2, 1, 306),
    "typed_compact": (2, 1, 306),
    # 008 (research U1, measured 2026-10-21 on 2.1.306): a `--settings` statusLine command gets
    # the documented status-line input. On an older or unknown CLI no status line is added and
    # the launch records `too_old`.
    "statusline_usage": (2, 1, 306),
}

_VERSION = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")
_TIMEOUT = 15


class Status(StrEnum):
    OK = "ok"
    MISSING = "missing"
    TOO_OLD = "too_old"
    UNPARSEABLE = "unparseable"


@dataclass(frozen=True)
class ToolCheck:
    tool: str
    status: Status
    found: tuple[int, ...] | None
    required: tuple[int, ...]

    @property
    def optional(self) -> bool:
        return self.tool in OPTIONAL


def parse_version(text: str) -> tuple[int, ...] | None:
    m = _VERSION.search(text)
    if not m:
        return None
    return tuple(int(g) for g in m.groups() if g is not None)


def meets(found: tuple[int, ...], required: tuple[int, ...]) -> bool:
    """Whether ``found`` is at least ``required``; a shorter version counts its missing parts
    as zero (``2.1`` meets ``2.1.0``)."""
    return found + (0,) * (len(required) - len(found)) >= required


def evaluate(tool: str, version_output: str | None) -> ToolCheck:
    required = MINIMUMS[tool]
    if version_output is None:
        return ToolCheck(tool, Status.MISSING, None, required)
    found = parse_version(version_output)
    if found is None:
        return ToolCheck(tool, Status.UNPARSEABLE, None, required)
    status = Status.OK if meets(found, required) else Status.TOO_OLD
    return ToolCheck(tool, status, found, required)


# The argv each tool prints its version with (no shell; also used by service/readiness).
VERSION_ARGS: dict[str, tuple[str, ...]] = {
    "claude": ("--version",),
    "tmux": ("-V",),
    "ttyd": ("--version",),
}


def _version_output(tool: str) -> str | None:
    exe = shutil.which(tool)
    if exe is None:
        return None
    try:
        r = subprocess.run(  # noqa: S603 — fixed argv, no shell
            [exe, *VERSION_ARGS[tool]], capture_output=True, text=True, timeout=_TIMEOUT
        )
    except subprocess.TimeoutExpired, OSError:
        return ""  # present but unusable -> UNPARSEABLE, never a pass
    return (r.stdout or r.stderr).strip()


def check_tool(tool: str) -> ToolCheck:
    return evaluate(tool, _version_output(tool))


def supports(capability: str, claude_version: tuple[int, ...] | None) -> bool:
    """True only when the installed Claude Code is known and at least the measured minimum.

    An unknown version never counts as support (Constitution V, VII)."""
    return claude_version is not None and meets(claude_version, CAPABILITIES[capability])


class SignIn(StrEnum):
    SIGNED_IN = "signed_in"
    SIGNED_OUT = "signed_out"
    UNKNOWN = "unknown"


def parse_auth_status(output: str) -> SignIn:
    """Read only ``loggedIn``; everything else in the output is ignored and discarded."""
    try:
        data: object = json.loads(output)
    except json.JSONDecodeError:
        return SignIn.UNKNOWN
    if not isinstance(data, dict):
        return SignIn.UNKNOWN
    logged_in = data.get("loggedIn")  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    if logged_in is True:
        return SignIn.SIGNED_IN
    if logged_in is False:
        return SignIn.SIGNED_OUT
    return SignIn.UNKNOWN


def check_sign_in() -> SignIn:
    exe = shutil.which("claude")
    if exe is None:
        return SignIn.UNKNOWN
    try:
        r = subprocess.run(  # noqa: S603 — fixed argv, no shell
            [exe, "auth", "status", "--json"], capture_output=True, text=True, timeout=_TIMEOUT
        )
    except subprocess.TimeoutExpired, OSError:
        return SignIn.UNKNOWN
    result = parse_auth_status(r.stdout)
    del r  # the raw output holds account details; drop it immediately
    return result
