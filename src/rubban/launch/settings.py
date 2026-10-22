"""The per-session settings file passed with ``--settings`` (contracts/hook-ingest.md).

It only adds: async command hooks that forward events to Rubban, ``claudeMdExcludes`` for
inherited instruction files the user did not keep, and two settings Rubban asks for:
``tui = "default"`` (Rubban reads the pane's scrollback, which fullscreen replaces) and
``remoteControlAtStartup`` as this launch chose (D-27). That they outrank the user's own is
INFERRED, not measured for these two keys: the Claude Code settings docs give the general order
(managed > command line > local project > shared project > user). Rubban does not rely on it for
truth: the board reads Remote Control from the session's own hooks, and ``status`` says only what
the command line asked for. It never sets permissions,
inbound-message policy or anything else, and it is never written into a member or the user's
own settings (Constitution II, IV). Hooks from every settings layer still run (research E10).

008 adds ``statusLine`` (research U2): Rubban's status-line wrapper (``rubban.statusfwd``), which
runs the owner's own status-line command first and unchanged, then reports an allow-listed
reading to the ingest socket. Which owner command that is comes from the owner's own settings
layers, read only, for the folder the session really starts in; Rubban adds none when managed
settings set one, when the owner turned it off, or when the owner's value is not a command.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import secrets
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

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
    *,
    hook: str,
    excludes: list[Path],
    plans_directory: str | None = None,
    remote_control: bool = False,
    status_line: dict[str, object] | None = None,
) -> dict[str, object]:
    entry = {"hooks": [{"type": "command", "command": hook, "async": True}]}
    data: dict[str, object] = {
        "claudeMdExcludes": [str(p) for p in excludes],
        "hooks": {event: [entry] for event in EVENTS},
        "tui": "default",
        "remoteControlAtStartup": remote_control,
    }
    if plans_directory:
        # Relative to the session's project root, which must be a Rubban-owned folder (the
        # lead's): Claude Code ignores a plans folder outside the project (research F7, S3).
        data["plansDirectory"] = plans_directory
    if status_line is not None:
        data["statusLine"] = status_line  # Rubban's wrapper (U2); never a permission key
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
    remote_control: bool = False,
    status_line: OwnerStatusLine | None = None,
) -> Path:
    """Owner-only settings file for one launch; ``token`` is that launch's hook secret.

    With ``launch`` (002) the file is per launch, so a resume gets its own file and secret.
    ``status_line`` is what ``owner_status_line`` found for the launch folder (None: the Claude
    Code in use is too old for it); Rubban's own status line is added only for ``none`` and
    ``command``, and only to a per-launch file (its readings name the launch)."""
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
    line = None
    if launch and status_line is not None and status_line.outcome in ("none", "command"):
        line = status_line_entry(
            status_command(socket=locs.ingest_socket, token=token, launch=launch,
                           owner=status_line.command),
            status_line,
        )  # fmt: skip
    data = build(
        hook=hook, excludes=excludes, plans_directory=plans_directory,
        remote_control=remote_control, status_line=line,
    )  # fmt: skip
    paths.write_private_file(target, json.dumps(data, indent=2).encode("utf-8"))
    if launch and status_line is not None:
        # What was decided and where it came from, for `rub status --show-config`: never the
        # owner's command text, which may embed a secret.
        record = {"outcome": status_line.outcome, "layer": status_line.layer}
        paths.write_private_file(status_line_record(target), json.dumps(record).encode("utf-8"))
    return target


# --- 008: the status line (research U2) ---------------------------------------------------------

log = logging.getLogger("rubban.launch")

# Claude Code's managed settings on macOS (docs: settings, "Settings files"). Read only.
MANAGED_SETTINGS = Path("/Library/Application Support/ClaudeCode/managed-settings.json")
SETTINGS_READ_MAX = 1024 * 1024

type Outcome = Literal["none", "command", "off", "unsupported", "managed"]
type StatusLineState = Literal["installed", "too_old", "owner_off", "owner_unsupported", "managed"]


@dataclass(frozen=True)
class OwnerStatusLine:
    """What the owner's settings say about the status line for one launch folder (U2).

    ``none``: no layer has the key; ``command``: the owner's command, passed through; ``off``:
    an explicit null or false; ``unsupported``: any other value; ``managed``: managed settings
    have the key. ``layer`` names the file that decided (``managed``, ``local``, ``project``,
    ``user``), None for ``none``."""

    outcome: Outcome
    command: str | None = None
    padding: int | None = None
    refresh_interval: int | None = None
    layer: str | None = None


def _read_layer(path: Path, layer: str) -> dict[str, object] | None:
    """One settings file as an object; None when it is absent, unreadable or malformed (which
    counts as "has no key" and is logged, without the file's content)."""
    try:
        with path.open("rb") as f:
            raw = f.read(SETTINGS_READ_MAX + 1)
    except FileNotFoundError, NotADirectoryError:
        return None
    except OSError:
        log.warning("status line: the %s settings layer is unreadable", layer)
        return None
    try:
        if len(raw) > SETTINGS_READ_MAX:
            raise ValueError("too large")
        data: object = json.loads(raw)
    except ValueError:
        log.warning("status line: the %s settings layer is unreadable (not a JSON object)", layer)
        return None
    if not isinstance(data, dict):
        log.warning("status line: the %s settings layer is unreadable (not a JSON object)", layer)
        return None
    return cast(dict[str, object], data)


def _bounded(value: object, low: int, high: int) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
        return value
    return None


def _decide(value: object, layer: str) -> OwnerStatusLine:
    if value is None or value is False:
        return OwnerStatusLine("off", layer=layer)
    if isinstance(value, dict):
        obj = cast(dict[str, object], value)
        command = obj.get("command")
        if obj.get("type") == "command" and isinstance(command, str) and command.strip():
            return OwnerStatusLine(
                "command",
                command=command,
                padding=_bounded(obj.get("padding"), 0, 10),
                refresh_interval=_bounded(obj.get("refreshInterval"), 1, 3600),
                layer=layer,
            )
    return OwnerStatusLine("unsupported", layer=layer)


def owner_status_line(
    folder: Path, config_dir: Path, managed_path: Path | None = None, *, local: bool = True
) -> OwnerStatusLine:
    """The owner's status line for a session starting in ``folder`` (the member, its separate
    copy, or the lead's own folder), from Claude Code's settings layers, read only. The first
    layer that HAS the key decides, so an explicit null in a higher layer never falls through to
    a lower one (C4). Managed settings with the key win outright: Rubban adds none.

    ``local=False`` skips ``settings.local.json``: a separate copy not created yet reads the
    project layer from its member folder, whose local layer is not the copy's (U9)."""
    managed = _read_layer(managed_path or MANAGED_SETTINGS, "managed")
    if managed is not None and "statusLine" in managed:
        return OwnerStatusLine("managed", layer="managed")
    layers = (
        *([(folder / ".claude" / "settings.local.json", "local")] if local else []),
        (folder / ".claude" / "settings.json", "project"),
        (config_dir / "settings.json", "user"),
    )
    for path, layer in layers:
        data = _read_layer(path, layer)
        if data is not None and "statusLine" in data:
            return _decide(data["statusLine"], layer)
    return OwnerStatusLine("none")


def status_command(*, socket: Path, token: str, launch: str, owner: str | None) -> str:
    """The settings ``command`` for Rubban's status line. The owner's command is one argv
    element (``--owner-command=<text>``), so the shell Claude Code runs never expands it; the
    wrapper hands it to ``/bin/sh -c`` itself (C3). Secrets and ids are attached with "=" (a
    secret may start with "-")."""
    return shlex.join(
        [
            sys.executable,
            "-m",
            "rubban.statusfwd",
            "--socket",
            str(socket),
            f"--token={token}",
            f"--launch={launch}",
            *([f"--owner-command={owner}"] if owner else []),
        ]
    )


def status_line_entry(command: str, owner: OwnerStatusLine) -> dict[str, object]:
    """Rubban's ``statusLine`` object: only the owner's validated ``padding`` and
    ``refreshInterval`` are copied onto it (C9)."""
    entry: dict[str, object] = {"type": "command", "command": command}
    if owner.padding is not None:
        entry["padding"] = owner.padding
    if owner.refresh_interval is not None:
        entry["refreshInterval"] = owner.refresh_interval
    return entry


def statusline_state(owner: OwnerStatusLine | None) -> StatusLineState:
    """``launch_record.statusline`` for a launch (C13): None means too old a Claude Code."""
    if owner is None:
        return "too_old"
    match owner.outcome:
        case "none" | "command":
            return "installed"
        case "off":
            return "owner_off"
        case "unsupported":
            return "owner_unsupported"
        case "managed":
            return "managed"


OUTCOMES: frozenset[str] = frozenset({"none", "command", "off", "unsupported", "managed"})
LAYERS: frozenset[str] = frozenset({"managed", "local", "project", "user"})
# Every outcome ``shown_status_line`` can give.
SHOWN_OUTCOMES: frozenset[str] = OUTCOMES | {"too_old", "started_before", "unknown"}
# A launch's recorded state when its record is gone: what it still says for sure.
_FROM_STATE = {"too_old": "too_old", "owner_off": "off", "owner_unsupported": "unsupported",
               "managed": "managed"}  # fmt: skip


def status_line_record(settings_file: Path) -> Path:
    """Beside a launch's settings file: the status line's outcome and layer, nothing else."""
    return settings_file.with_name(
        settings_file.name.removesuffix(".settings.json") + ".statusline.json"
    )


def shown_status_line(state: str | None, settings_path: str | None) -> dict[str, str | None]:
    """``rub status --show-config``'s status line for one launch: the outcome (``none``,
    ``command``, ``off``, ``unsupported``, ``managed``, ``too_old``, ``started_before`` or
    ``unknown``) and the settings layer that decided it. Never the owner's command (it may embed
    a secret)."""
    if state is None:  # launched before 008 (data-model: started_before)
        return {"outcome": "started_before", "layer": None}
    if state == "too_old":
        return {"outcome": "too_old", "layer": None}
    data: object = None
    if settings_path:
        with contextlib.suppress(OSError, ValueError):
            data = json.loads(status_line_record(Path(settings_path)).read_bytes())
    if isinstance(data, dict):
        rec = cast(dict[str, object], data)
        outcome, layer = rec.get("outcome"), rec.get("layer")
        if outcome in OUTCOMES and (layer is None or layer in LAYERS):
            return {"outcome": cast(str, outcome), "layer": cast(str | None, layer)}
    return {"outcome": _FROM_STATE.get(state, "unknown"), "layer": None}
