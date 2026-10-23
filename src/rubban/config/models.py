"""Workspace and service configuration (contracts/workspace-config.md, data-model.md).

Validation failures carry stable codes; the CLI turns codes into catalogue text.
"""

from __future__ import annotations

import ipaddress
import os
import re
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal

import tomli_w
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from rubban import paths

SLUG = r"^[a-z0-9][a-z0-9-]{0,31}$"  # never starts with "-": names become CLI arguments
# "all" is the room's everyone-mention; "room" is the lead's thread name (FR-088).
RESERVED_MEMBER_NAMES = frozenset({"lead", "all", "room"})
# 011 FR-005a: board addresses are /<project>/…; these are the service's own paths.
RESERVED_PROJECT_NAMES = frozenset({"api", "term", "i18n", "console", "assets"})
ROLE_MAX = 500
_THIS_NET = ipaddress.ip_network("0.0.0.0/8")
# The permission-bypass flag or mode, refused in commands Rubban runs unseen: plain, quoted or
# escaped spellings (shell quotes and backslashes are removed before matching).
_SHELL_QUOTING = re.compile(r"[\"'\\]")
_BYPASS = re.compile(r"dangerously[-_]skip[-_]permissions|bypass[-_]?permissions", re.IGNORECASE)
_CGNAT = ipaddress.ip_network("100.64.0.0/10")  # private-data: allow (overlay VPN range)
Slug = Annotated[str, Field(pattern=SLUG)]
SLUG_RE = re.compile(SLUG)
Signal = Literal["git", "claude_md", "agents_md", "claude_dir", "specify"]


class ConfigError(ValueError):
    """A configuration file is invalid. ``code`` is a stable catalogue key suffix."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _absolute(v: Path) -> Path:
    if not v.is_absolute():
        raise ValueError("path_not_absolute")
    return Path(os.path.normpath(v))  # "/ws/x/../api" is "/ws/api": one folder, one member


WindowName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,31}$")]  # never numeric: tmux
# would read a numeric name as a window index.


COPY_WINDOW_PREFIX = "wt-"  # windows of conversations in separate copies (US8): wt-<slug>


class StartCommand(_Strict):
    name: WindowName
    command: str = Field(min_length=1)

    @field_validator("name")
    @classmethod
    def _not_a_copy_window(cls, v: str) -> str:
        # A side window named like a copy conversation's window would be taken for it (and a
        # copy start would refuse or replace it): the prefix is Rubban's (Codex G010-3).
        if v.startswith(COPY_WINDOW_PREFIX):
            raise ValueError("start_command_name_reserved")
        return v

    @field_validator("command")
    @classmethod
    def _no_bypass(cls, v: str) -> str:
        # A side window is not shown as a session on the board, so it can never carry a
        # permission bypass (Constitution IV: "shown on the board while active"; akhiq T090
        # cycles 4-5). Sessions belong in members, where the board shows them. This catches a
        # mistake, not a determined user: a command assembled at run time (a variable, a
        # settings file) is the user's own shell command and cannot be read in advance.
        if _BYPASS.search(_SHELL_QUOTING.sub("", v)):
            raise ValueError("start_command_bypass")
        return v


class Member(_Strict):
    name: Slug
    path: Path
    role: str = Field(default="", max_length=ROLE_MAX)
    model: str | None = None
    start_commands: tuple[StartCommand, ...] = ()
    inherit: tuple[Path, ...] = ()
    detected: tuple[Signal, ...] = ()
    bypass_permissions: bool = False
    # Give this member's conversations the project brief (FR-051), and allow conversations in
    # Claude Code's own separate working copies inside this folder (US8, Constitution II v1.5.0).
    brief: bool = False
    worktrees: bool = False
    # Claude Code's own Remote Control for this member's sessions (D-27): None follows the
    # project's ``remote_control``; True or False overrides it.
    remote_control: bool | None = None

    _abs_path = field_validator("path")(_absolute)

    @field_validator("inherit")
    @classmethod
    def _abs_inherit(cls, v: tuple[Path, ...]) -> tuple[Path, ...]:
        return tuple(_absolute(p) for p in v)

    @field_validator("name")
    @classmethod
    def _not_reserved(cls, v: str) -> str:
        if v in RESERVED_MEMBER_NAMES:
            raise ValueError("member_name_reserved")
        return v

    @model_validator(mode="after")
    def _unique_windows(self) -> Member:
        names = [c.name for c in self.start_commands]
        if len(names) != len(set(names)) or "claude" in names:
            raise ValueError("start_command_names_not_unique")
        return self


class Lead(_Strict):
    enabled: bool = True
    model: str | None = None
    remote_control: bool | None = None  # None: the project's ``remote_control`` (D-27)


class History(_Strict):
    """How long each conversation's record is kept (FR-006, D-23)."""

    max_age_days: int = Field(default=365, ge=1, le=3650)
    max_messages: int = Field(default=2000, ge=50, le=20000)


class Tools(_Strict):
    """The project's workbench tools (007 research W1), each off until the owner turns it on.
    Notes are pinned on files, so they count only with files on (``on``; W9.13)."""

    files: bool = False
    notes: bool = False
    prs: bool = False
    memory: bool = False
    partner: bool = False

    def on(self, name: str) -> bool:
        if name == "notes":
            return self.notes and self.files
        return self.model_dump().get(name) is True

    def enabled(self) -> list[str]:
        return [t for t in TOOL_NAMES if self.on(t)]


TOOL_NAMES: tuple[str, ...] = tuple(Tools.model_fields)


_PREFIX = re.compile(r"^[A-Za-z]{1,6}$")


class TicketsCfg(_Strict):
    """Conversations as tickets (011): the reference prefix (``RB`` in ``RB-1083``), whether the
    lead may bring agents in without the user confirming, and how many running threads may share
    one folder (data-model.md, ``[tickets]``)."""

    prefix: str | None = None  # None: derived from the project name (``derive_prefix``)
    lead_may_add_agents: bool = False
    folder_limit: int = Field(default=3, ge=1, le=8)

    @field_validator("prefix")
    @classmethod
    def _prefix(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if not _PREFIX.match(v):
            raise ValueError("ticket_prefix_invalid")
        return v.upper()


def derive_prefix(slug: str) -> str:
    """The default prefix: the initials of a name of two to four words (``my-web-app`` → ``MWA``),
    else its first two letters (``rubban`` → ``RU``); ``T`` for a name with no letters."""
    words = [w for w in re.split(r"[-_]", slug) if any(c.isalpha() for c in w)]
    if 2 <= len(words) <= 4:
        return "".join(next(c for c in w if c.isalpha()) for w in words).upper()
    letters = "".join(c for c in slug if c.isascii() and c.isalpha())
    return letters[:2].upper() or "T"


class BoardCfg(_Strict):
    # False: conversations start, resume and branch only from the CLI (FR-018).
    start_conversations: bool = True
    tools: Tools = Tools()


class Preset(_Strict):
    """Saved start settings (FR-019). There is deliberately no permission field."""

    name: Slug
    mode: Literal["normal", "plan"] = "normal"
    model: str | None = None
    brief: bool = False
    side_windows: bool = True


class Workspace(_Strict):
    schema_: Literal[1] = Field(alias="schema", default=1)
    name: Slug
    root: Path
    lead: Lead = Lead()
    # Launch every session with Claude Code's Remote Control (D-27). Off by default: a session
    # reachable from claude.ai and the Claude app is the owner's choice, per project, per member
    # (``Member.remote_control``, ``Lead.remote_control``) or per launch.
    remote_control: bool = False
    # Show Claude Code's own cost estimate (its status line's ``cost.total_cost_usd``) on the
    # board for this project (008). Off by default: the figure is an estimate at list price.
    show_cost: bool = False
    history: History = History()
    board: BoardCfg = BoardCfg()
    tickets: TicketsCfg = TicketsCfg()
    presets: tuple[Preset, ...] = ()
    members: tuple[Member, ...] = Field(min_length=1)

    _abs_root = field_validator("root")(_absolute)

    @model_validator(mode="after")
    def _checks(self) -> Workspace:
        if self.name in RESERVED_PROJECT_NAMES:
            raise ValueError("project_name_reserved")
        names = [m.name for m in self.members]
        if len(names) != len(set(names)):
            raise ValueError("member_names_not_unique")
        member_paths = [m.path for m in self.members]
        if len(member_paths) != len(set(member_paths)):
            raise ValueError("member_paths_not_unique")
        if any(m.bypass_permissions for m in self.members):
            # Constitution IV: the field exists so this refusal is explicit and testable.
            raise ValueError("bypass_permissions_not_supported")
        preset_names = [p.name for p in self.presets]
        if len(preset_names) != len(set(preset_names)):
            raise ValueError("preset_names_not_unique")
        return self

    @property
    def ticket_prefix(self) -> str:
        return self.tickets.prefix or derive_prefix(self.name)

    def member(self, name: str) -> Member | None:
        return next((m for m in self.members if m.name == name), None)

    def remote_control_for(self, member: str | None) -> tuple[bool, str]:
        """Whether a new session of ``member`` (None: the lead) gets Remote Control, and which
        setting decided it: ``"member"``, ``"lead"`` or ``"project"`` (D-27). A one-off launch
        choice overrides both and is the caller's."""
        m = self.member(member) if member is not None else None
        own = self.lead.remote_control if member is None else (m.remote_control if m else None)
        if own is not None:
            return own, "lead" if member is None else "member"
        return self.remote_control, "project"

    def protected_roots(self) -> list[Path]:
        return [self.root, *(m.path for m in self.members)]


PRIVATE = "private"  # listen.host: loopback and every private address of this machine


def private_address(v: str) -> bool:
    """Loopback or a private-network address: never a public or every-interface one."""
    try:
        ip = ipaddress.ip_address(v.split("%")[0])
    except ValueError:
        return False
    if ip.is_unspecified or ip.is_link_local or ip.is_multicast or ip in _THIS_NET:
        return False  # 0.0.0.0 / :: bind every interface
    cgnat = ip.version == 4 and ip in _CGNAT
    return ip.is_loopback or ip.is_private or cgnat  # Constitution VIII


class Listen(_Strict):
    # One address, a list of them, or "private": loopback plus every private-network address
    # this machine has when the service starts (LAN, VPN). Public addresses are always refused.
    host: str | tuple[str, ...] = "127.0.0.1"
    port: int = Field(default=8420, ge=1, le=65535)

    @field_validator("host")
    @classmethod
    def _private_only(cls, v: str | tuple[str, ...]) -> str | tuple[str, ...]:
        hosts = (v,) if isinstance(v, str) else v
        if not hosts or len(set(hosts)) != len(hosts):
            raise ValueError("listen_host_must_be_ip")
        for h in hosts:
            if h in ("localhost", PRIVATE) and isinstance(v, str):
                continue  # names only on their own, never inside a list
            try:
                ipaddress.ip_address(h)
            except ValueError as exc:
                raise ValueError("listen_host_must_be_ip") from exc
            if not private_address(h):
                raise ValueError("listen_host_not_private")
        return v


class SessionCfg(_Strict):
    lifetime_hours: int = Field(default=720, ge=1, le=24 * 365)


class AuthCfg(_Strict):
    max_failures: int = Field(default=5, ge=1, le=100)
    backoff_seconds: int = Field(default=30, ge=1, le=86400)


class TerminalCfg(_Strict):
    enabled: bool = False  # FR-068: off unless the operator turns it on
    idle_minutes: int = Field(default=15, ge=1, le=24 * 60)


class ConsoleCfg(_Strict):
    # 009 FR-004: the rub console is off unless the owner turns it on (it also needs [terminal]).
    enabled: bool = False
    # 009 FR-006: how long the console record keeps each line, in days.
    keep_days: int = Field(default=90, ge=1, le=3650)


class ComposerCfg(_Strict):
    # Off until the maintainer decides (G002): typing into sessions from the board is guarded
    # (research E16) but the residual race is a judgement call (research R7).
    enabled: bool = False
    # Answer one pending permission request from the board ("Allow once" / "Deny"), under
    # Constitution IV's explicit-answer exception (FR-100 to FR-102). Off unless the owner
    # turns it on.
    answer_permissions: bool = False


class ServiceBoardCfg(_Strict):
    # 004 US4 (research P5.2): "Open on this computer" runs macOS ``open`` on a file an agent
    # named. Off unless the owner turns it on: an unregistered local reverse proxy cannot be told
    # apart from a browser on this computer, so any local proxy belongs in ``trusted_proxies``.
    open_locally: bool = False


class Service(_Strict):
    schema_: Literal[1] = Field(alias="schema", default=1)
    trusted_proxies: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    listen: Listen = Listen()
    session: SessionCfg = SessionCfg()
    auth: AuthCfg = AuthCfg()
    terminal: TerminalCfg = TerminalCfg()
    console: ConsoleCfg = ConsoleCfg()
    composer: ComposerCfg = ComposerCfg()
    board: ServiceBoardCfg = ServiceBoardCfg()

    @field_validator("trusted_proxies")
    @classmethod
    def _networks(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        for item in v:
            try:
                net = ipaddress.ip_network(item, strict=False)
            except ValueError as exc:
                raise ValueError("trusted_proxy_invalid") from exc
            if net.prefixlen == 0:
                raise ValueError("trusted_proxy_too_broad")  # would trust every peer
        return v


def _first_code(exc: ValidationError) -> ConfigError:
    err = exc.errors()[0]
    loc = ".".join(str(p) for p in err["loc"])
    msg = str(err.get("msg", ""))
    code = msg.removeprefix("Value error, ") if msg.startswith("Value error, ") else err["type"]
    return ConfigError(code, loc)


def _read_toml(path: Path) -> dict[str, object]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError("config_not_found", str(path)) from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError("config_invalid_toml", str(exc)) from exc


def load_workspace(path: Path) -> Workspace:
    try:
        return Workspace.model_validate(_read_toml(path))
    except ValidationError as exc:
        raise _first_code(exc) from exc


def load_service(path: Path) -> Service:
    if not path.exists():
        return Service()
    try:
        return Service.model_validate(_read_toml(path))
    except ValidationError as exc:
        raise _first_code(exc) from exc


def dump_workspace(ws: Workspace) -> str:
    data = ws.model_dump(mode="json", by_alias=True, exclude_none=True)
    # Keep the file tidy: drop default-valued member flags.
    for m in data["members"]:
        for flag in ("bypass_permissions", "brief", "worktrees"):
            if not m.get(flag):
                m.pop(flag, None)
    for flag in ("remote_control", "show_cost"):
        if not data.get(flag):
            data.pop(flag, None)
    if not any(data["board"]["tools"].values()):  # 007: all off is the default, not written
        data["board"].pop("tools")
    board_default = BoardCfg().model_dump(mode="json")
    board_default.pop("tools")
    for section, default in (("history", History().model_dump(mode="json")),
                             ("board", board_default)):  # fmt: skip
        if data.get(section) == default:
            data.pop(section)
    if not data.get("presets"):
        data.pop("presets", None)
    if data.get("tickets") == TicketsCfg().model_dump(mode="json", exclude_none=True):
        data.pop("tickets")
    return tomli_w.dumps(data)


def save_workspace(locs: paths.Locations, ws: Workspace) -> Path:
    paths.check_locations(locs, ws.protected_roots())
    target = locs.workspaces / f"{ws.name}.toml"
    paths.write_private_file(target, dump_workspace(ws).encode("utf-8"))
    return target


def prefix_clashes(workspaces: Sequence[Workspace]) -> dict[str, list[str]]:
    """Prefixes used by more than one project, each with the projects using it. A reference must
    name one ticket (FR-003); the historical prefixes in the state database are checked by the
    commands that change a prefix."""
    by_prefix: dict[str, list[str]] = {}
    for ws in workspaces:
        by_prefix.setdefault(ws.ticket_prefix, []).append(ws.name)
    return {p: names for p, names in by_prefix.items() if len(names) > 1}


def list_workspaces(locs: paths.Locations) -> list[str]:
    if not locs.workspaces.is_dir():
        return []
    return sorted(p.stem for p in locs.workspaces.glob("*.toml"))
