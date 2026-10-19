"""The per-session settings file passed with ``--settings`` (contracts/hook-ingest.md).

It only adds: async command hooks that forward events to Rubban, and ``claudeMdExcludes`` for
inherited instruction files the user did not keep. It never sets permissions, inbound-message
policy or anything else, and it is never written into a member or the user's own settings
(Constitution II, IV). Hooks from every settings layer still run (research E10).
"""

from __future__ import annotations

import json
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


def hook_command(*, workspace: str, member: str, socket: Path, spool: Path) -> str:
    """The forwarder runs with this interpreter, so it is the same Rubban that launched."""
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
        ]
    )


def build(*, hook: str, excludes: list[Path]) -> dict[str, object]:
    entry = {"hooks": [{"type": "command", "command": hook, "async": True}]}
    return {
        "claudeMdExcludes": [str(p) for p in excludes],
        "hooks": {event: [entry] for event in EVENTS},
    }


def write(locs: paths.Locations, *, workspace: str, member: str, excludes: list[Path]) -> Path:
    target = locs.workspace_state(workspace) / "launch" / f"{member}.settings.json"
    hook = hook_command(
        workspace=workspace,
        member=member,
        socket=locs.ingest_socket,
        spool=locs.spool / f"{workspace}.jsonl",
    )
    data = build(hook=hook, excludes=excludes)
    paths.write_private_file(target, json.dumps(data, indent=2).encode("utf-8"))
    return target
