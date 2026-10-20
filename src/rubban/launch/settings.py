"""The per-session settings file passed with ``--settings`` (contracts/hook-ingest.md).

It only adds: async command hooks that forward events to Rubban, and ``claudeMdExcludes`` for
inherited instruction files the user did not keep. It never sets permissions, inbound-message
policy or anything else, and it is never written into a member or the user's own settings
(Constitution II, IV). Hooks from every settings layer still run (research E10).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import shlex
import sys
from pathlib import Path

from rubban import paths

EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "Notification",
    "PermissionRequest",
    "Stop",
    "StopFailure",
    "PreToolUse",
    "PostToolUse",
    "PermissionDenied",
    "SubagentStart",
    "SubagentStop",
    "SessionEnd",
)


def hook_command(
    *,
    workspace: str,
    member: str,
    socket: Path,
    spool: Path,
    token: str | None = None,
    launch: str | None = None,
) -> str:
    """The forwarder runs with this interpreter, so it is the same Rubban that launched.

    ``token`` is this launch's secret: only this session's hooks know it, so the service can
    tell its events from anyone else's (names and folders are public; the token is not)."""
    return shlex.join(
        [
            sys.executable,
            "-m",
            "rubban.hookfwd",
            "--ws",
            workspace,
            "--member",
            member,
            "--socket",
            str(socket),
            "--spool",
            str(spool),
            # Attached with "=": a secret may start with "-", which argparse would otherwise
            # read as a missing value and drop every event (akhiq T090 cycle 6 E1).
            *([f"--token={token}"] if token else []),
            *([f"--launch={launch}"] if launch else []),
        ]
    )


def build(
    *, hook: str, excludes: list[Path], plans_directory: str | None = None
) -> dict[str, object]:
    entry = {"hooks": [{"type": "command", "command": hook, "async": True}]}
    data: dict[str, object] = {
        "claudeMdExcludes": [str(p) for p in excludes],
        "hooks": {event: [entry] for event in EVENTS},
    }
    if plans_directory:
        # Relative to the session's project root, which must be a Rubban-owned folder (the
        # lead's): Claude Code ignores a plans folder outside the project (research F7, S3).
        data["plansDirectory"] = plans_directory
    return data


PLANS_FOLDER = "plans"


def plans_directory(launch: str) -> str:
    """``plansDirectory`` for one lead plan launch, relative to the lead's own folder (S3)."""
    return f"./{PLANS_FOLDER}/{launch}"


def new_token() -> str:
    return secrets.token_urlsafe(24)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def write(
    locs: paths.Locations,
    *,
    workspace: str,
    member: str,
    excludes: list[Path],
    token: str,
    launch: str | None = None,
    plans_directory: str | None = None,
) -> Path:
    """Owner-only settings file for one launch; ``token`` is that launch's hook secret.

    With ``launch`` (002) the file is per launch, so a resume gets its own file and secret."""
    name = launch or member
    target = locs.workspace_state(workspace) / "launch" / f"{name}.settings.json"
    hook = hook_command(
        workspace=workspace,
        member=member,
        socket=locs.ingest_socket,
        spool=locs.spool / f"{workspace}.jsonl",
        token=token,
        launch=launch,
    )
    data = build(hook=hook, excludes=excludes, plans_directory=plans_directory)
    paths.write_private_file(target, json.dumps(data, indent=2).encode("utf-8"))
    return target
