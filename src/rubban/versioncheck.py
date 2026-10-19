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
    "tmux": (3, 7),
    "ttyd": (1, 7, 7),
}
OPTIONAL = frozenset({"ttyd"})  # without it the web terminal is unavailable, nothing else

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


def evaluate(tool: str, version_output: str | None) -> ToolCheck:
    required = MINIMUMS[tool]
    if version_output is None:
        return ToolCheck(tool, Status.MISSING, None, required)
    found = parse_version(version_output)
    if found is None:
        return ToolCheck(tool, Status.UNPARSEABLE, None, required)
    padded = found + (0,) * (len(required) - len(found))
    status = Status.OK if padded >= required else Status.TOO_OLD
    return ToolCheck(tool, status, found, required)


_VERSION_ARGS = {"claude": ["--version"], "tmux": ["-V"], "ttyd": ["--version"]}


def _version_output(tool: str) -> str | None:
    exe = shutil.which(tool)
    if exe is None:
        return None
    try:
        r = subprocess.run(  # noqa: S603 — fixed argv, no shell
            [exe, *_VERSION_ARGS[tool]], capture_output=True, text=True, timeout=_TIMEOUT
        )
    except subprocess.TimeoutExpired, OSError:
        return ""  # present but unusable -> UNPARSEABLE, never a pass
    return (r.stdout or r.stderr).strip()


def check_tool(tool: str) -> ToolCheck:
    return evaluate(tool, _version_output(tool))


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
