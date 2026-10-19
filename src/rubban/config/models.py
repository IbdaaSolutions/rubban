"""Workspace and service configuration (contracts/workspace-config.md, data-model.md).

Validation failures carry stable codes; the CLI turns codes into catalogue text.
"""

from __future__ import annotations

import ipaddress
import os
import re
import tomllib
from pathlib import Path
from typing import Annotated, Literal

import tomli_w
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from rubban import paths

SLUG = r"^[a-z0-9][a-z0-9-]{0,31}$"  # never starts with "-": names become CLI arguments
# "all" is the room's everyone-mention; "room" is the lead's thread name (FR-088).
RESERVED_MEMBER_NAMES = frozenset({"lead", "all", "room"})
ROLE_MAX = 500
_THIS_NET = ipaddress.ip_network("0.0.0.0/8")
# The permission-bypass flag or mode, refused in commands Rubban runs unseen: plain, quoted or
# escaped spellings (shell quotes and backslashes are removed before matching).
_SHELL_QUOTING = re.compile(r"[\"'\\]")
_BYPASS = re.compile(r"dangerously[-_]skip[-_]permissions|bypass[-_]?permissions", re.IGNORECASE)
_CGNAT = ipaddress.ip_network("100.64.0.0/10")  # private-data: allow (overlay VPN range)
Slug = Annotated[str, Field(pattern=SLUG)]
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


class StartCommand(_Strict):
    name: WindowName
    command: str = Field(min_length=1)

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


class Workspace(_Strict):
    schema_: Literal[1] = Field(alias="schema", default=1)
    name: Slug
    root: Path
    lead: Lead = Lead()
    members: tuple[Member, ...] = Field(min_length=1)

    _abs_root = field_validator("root")(_absolute)

    @model_validator(mode="after")
    def _checks(self) -> Workspace:
        names = [m.name for m in self.members]
        if len(names) != len(set(names)):
            raise ValueError("member_names_not_unique")
        member_paths = [m.path for m in self.members]
        if len(member_paths) != len(set(member_paths)):
            raise ValueError("member_paths_not_unique")
        if any(m.bypass_permissions for m in self.members):
            # Constitution IV: the field exists so this refusal is explicit and testable.
            raise ValueError("bypass_permissions_not_supported")
        return self

    def member(self, name: str) -> Member | None:
        return next((m for m in self.members if m.name == name), None)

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


class ComposerCfg(_Strict):
    # Off until the maintainer decides (G002): typing into sessions from the board is guarded
    # (research E16) but the residual race is a judgement call (research R7).
    enabled: bool = False
    # Answer one pending permission request from the board ("Allow once" / "Deny"), under
    # Constitution IV's explicit-answer exception (FR-100 to FR-102). Off unless the owner
    # turns it on.
    answer_permissions: bool = False


class Service(_Strict):
    schema_: Literal[1] = Field(alias="schema", default=1)
    trusted_proxies: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    listen: Listen = Listen()
    session: SessionCfg = SessionCfg()
    auth: AuthCfg = AuthCfg()
    terminal: TerminalCfg = TerminalCfg()
    composer: ComposerCfg = ComposerCfg()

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
        if not m.get("bypass_permissions"):
            m.pop("bypass_permissions", None)
    return tomli_w.dumps(data)


def save_workspace(locs: paths.Locations, ws: Workspace) -> Path:
    paths.check_locations(locs, ws.protected_roots())
    target = locs.workspaces / f"{ws.name}.toml"
    paths.write_private_file(target, dump_workspace(ws).encode("utf-8"))
    return target


def list_workspaces(locs: paths.Locations) -> list[str]:
    if not locs.workspaces.is_dir():
        return []
    return sorted(p.stem for p in locs.workspaces.glob("*.toml"))
