"""Workspace and service configuration (contracts/workspace-config.md, data-model.md).

Validation failures carry stable codes; the CLI turns codes into catalogue text.
"""

from __future__ import annotations

import ipaddress
import os
import re
import secrets
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Literal, cast
from urllib.parse import urlsplit

import tomli_w
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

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
# 012 R1: a member's identity across renames. Written once (``with_ids``), never shown or edited.
MEMBER_ID_LEN = 12
MEMBER_ID = rf"^[a-z0-9]{{{MEMBER_ID_LEN}}}$"
MEMBER_ID_RE = re.compile(MEMBER_ID)
_ID_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
MemberId = Annotated[str, Field(pattern=MEMBER_ID)]
LEAD_PARTICIPANT = "lead"  # ``overlap_confirmed.participant``: a member id or the lead
# Locations passed as validation context (``load_workspace(path, locs)``) let the model refuse a
# lead folder inside Rubban's own folders; without them ``save_workspace`` still refuses it.
LOCATIONS_CONTEXT = "locations"


Loc = tuple[str | int, ...]


class ConfigError(ValueError):
    """A configuration file is invalid. ``code`` is a stable catalogue key suffix. ``loc`` is
    the field the problem is in (``("members", 1, "name")``), for a validation problem; ``()``
    for the definition as a whole, None when it is not about one field (a missing file)."""

    def __init__(self, code: str, detail: str = "", loc: Loc | None = None) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail
        self.loc = loc


class _At(ValueError):
    """A whole-model check's refusal naming the field it is about (pydantic gives a model
    validator's error the model's own location): ``str()`` stays the bare code."""

    def __init__(self, code: str, *loc: str | int) -> None:
        super().__init__(code)
        self.loc: Loc = loc


def _repeat(values: Sequence[object]) -> int | None:
    """The index of the first value seen before, else None."""
    seen: set[object] = set()
    for i, v in enumerate(values):
        if v in seen:
            return i
        seen.add(v)
    return None


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _absolute(v: Path) -> Path:
    if not v.is_absolute():
        raise ValueError("path_not_absolute")
    return Path(os.path.normpath(v))  # "/ws/x/../api" is "/ws/api": one folder, one member


def _absolute_all(v: tuple[Path, ...]) -> tuple[Path, ...]:
    return tuple(_absolute(p) for p in v)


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
    # None only in a file written before 012; ``save_workspace`` gives it one (``with_ids``).
    id: MemberId | None = None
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
    archived_at: AwareDatetime | None = None  # 012 FR-015: absent = active

    _abs_path = field_validator("path")(_absolute)
    _abs_inherit = field_validator("inherit")(_absolute_all)

    @field_validator("name")
    @classmethod
    def _not_reserved(cls, v: str) -> str:
        if v in RESERVED_MEMBER_NAMES:
            raise ValueError("member_name_reserved")
        return v

    @model_validator(mode="after")
    def _unique_windows(self) -> Member:
        names = [c.name for c in self.start_commands]
        clash = _repeat(names)
        if clash is None and "claude" in names:
            clash = names.index("claude")
        if clash is not None:
            raise _At("start_command_names_not_unique", "start_commands", clash, "name")
        return self


class OverlapConfirmation(_Strict):
    """An overlap the owner confirmed (012 FR-037, FR-038): ``participant`` (a member id or
    ``lead``) of ``project`` at the resolved folder ``path``. It counts only while both paths are
    unchanged; deciding that is the caller's."""

    project: Slug
    participant: str
    path: Path

    _abs_path = field_validator("path")(_absolute)

    @field_validator("participant")
    @classmethod
    def _participant(cls, v: str) -> str:
        if v != LEAD_PARTICIPANT and not MEMBER_ID_RE.match(v):
            raise ValueError("overlap_participant_invalid")
        return v


class Lead(_Strict):
    enabled: bool = True
    model: str | None = None
    remote_control: bool | None = None  # None: the project's ``remote_control`` (D-27)
    # 012 R6: None runs the lead in Rubban's own folder for the project (every pre-012 file).
    # Structural checks only: a folder that vanished still loads (FR-039); existence and
    # readability are checked when it is chosen and at launch.
    folder: Path | None = None
    inherit: tuple[Path, ...] = ()  # kept inherited instruction files, as for members
    detected: tuple[Signal, ...] = ()  # baseline for "signals changed", as for members
    overlap_confirmed: tuple[OverlapConfirmation, ...] = ()

    _abs_inherit = field_validator("inherit")(_absolute_all)

    @field_validator("folder")
    @classmethod
    def _abs_folder(cls, v: Path | None) -> Path | None:
        return None if v is None else _absolute(v)


def lead_folder_is_rubbans(locs: paths.Locations, folder: Path) -> bool:
    """Whether ``folder`` is (inside) one of Rubban's own folders: config, state, runtime.
    Compared after resolving links, as ``paths.check_locations`` does. The reverse (one of
    Rubban's folders inside the lead folder) is ``check_locations`` with ``protected_roots``."""
    target = folder.resolve()
    return any(
        target.is_relative_to(loc.resolve()) for loc in (locs.config, locs.state, locs.runtime)
    )


def check_lead_folder(locs: paths.Locations, ws: Workspace) -> None:
    """ConfigError ``lead_folder_rubban`` when the lead's chosen folder is Rubban's own."""
    if ws.lead.folder is not None and lead_folder_is_rubbans(locs, ws.lead.folder):
        raise ConfigError("lead_folder_rubban", "lead.folder", ("lead", "folder"))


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
    one folder (data-model.md, ``[tickets]``). 013: after how many days without activity an
    open conversation is closed, None (the default) for never. ``lead_may_add_agents`` None
    (the default): as the server's ``[tickets]`` says."""

    prefix: str | None = None  # None: derived from the project name (``derive_prefix``)
    lead_may_add_agents: bool | None = None
    folder_limit: int = Field(default=3, ge=1, le=8)
    auto_close_days: int | None = Field(default=None, ge=1, le=365)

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
    archived_at: AwareDatetime | None = None  # 012 FR-021: absent = active
    history: History = History()
    board: BoardCfg = BoardCfg()
    tickets: TicketsCfg = TicketsCfg()
    presets: tuple[Preset, ...] = ()
    # 012 FR-012: may be empty when the lead is on; no member and no lead is ``no_agents``.
    members: tuple[Member, ...] = Field(default=(), min_length=0)

    _abs_root = field_validator("root")(_absolute)

    @model_validator(mode="after")
    def _checks(self, info: ValidationInfo) -> Workspace:
        if self.name in RESERVED_PROJECT_NAMES:
            raise _At("project_name_reserved", "name")
        if not self.members and not self.lead.enabled:
            raise _At("no_agents", "members")
        context: object = info.context
        given = cast(dict[str, object], context) if isinstance(context, dict) else {}
        locs = given.get(LOCATIONS_CONTEXT)
        folder = self.lead.folder
        if isinstance(locs, paths.Locations) and folder and lead_folder_is_rubbans(locs, folder):
            raise _At("lead_folder_rubban", "lead", "folder")
        ids = [m.id for m in self.members]
        clash = _repeat([i if i is not None else object() for i in ids])  # None never clashes
        if clash is not None:
            raise _At("member_ids_not_unique", "members", clash, "id")
        if (clash := _repeat([m.name for m in self.members])) is not None:
            raise _At("member_names_not_unique", "members", clash, "name")
        if (clash := _repeat([m.path for m in self.members])) is not None:
            raise _At("member_paths_not_unique", "members", clash, "path")
        bypass = [i for i, m in enumerate(self.members) if m.bypass_permissions]
        if bypass:
            # Constitution IV: the field exists so this refusal is explicit and testable.
            raise _At(
                "bypass_permissions_not_supported", "members", bypass[0], "bypass_permissions"
            )
        if (clash := _repeat([p.name for p in self.presets])) is not None:
            raise _At("preset_names_not_unique", "presets", clash, "name")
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
        lead = [self.lead.folder] if self.lead.folder is not None else []
        return [self.root, *(m.path for m in self.members), *lead]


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
    idle_minutes: int = Field(default=15, ge=1, le=24 * 60)  # the rub console only (016)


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


_MAPPED = ipaddress.IPv6Network((0xFFFF << 32, 96))  # the IPv4-mapped range


def canonical_network(value: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
    """A saved address or range in the form peers are compared in (015 research D14): an
    IPv4-mapped IPv6 address or range becomes its IPv4 one, as ``canonical_ip`` does for a
    peer. Raises ValueError for no address."""
    net = ipaddress.ip_network(value.strip(), strict=False)
    if isinstance(net, ipaddress.IPv6Network) and net.prefixlen >= 96 and net.subnet_of(_MAPPED):
        low = int(net.network_address) & 0xFFFFFFFF
        return ipaddress.IPv4Network((low, net.prefixlen - 96))
    return net


def canonical_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """One form for an address everywhere Rubban compares peers (015 research D14): parsed, an
    IPv6 scope dropped, an IPv4-mapped IPv6 address turned into its IPv4 address. None when it
    is no address."""
    try:
        ip = ipaddress.ip_address(value.strip().split("%")[0])
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


ACCESS_ANY = "any"
ACCESS_PROXY_ONLY = "proxy_only"


class AccessCfg(_Strict):
    """015 US3: who may connect, checked before any route (``service.access``). None of it
    removes sign-in (Constitution VIII)."""

    # "any": direct and proxied; "proxy_only": trusted proxies and this computer only.
    mode: Literal["any", "proxy_only"] = ACCESS_ANY
    # The https origin the reverse proxy serves ("" = none). Set: a trusted proxy's request
    # must forward exactly this host, and live connections from this origin are accepted.
    public_url: str = ""
    # A trusted proxy's request must say it arrived as https.
    require_https: bool = False
    # TCP peer addresses refused outright.
    blocked: tuple[str, ...] = ()

    @field_validator("public_url")
    @classmethod
    def _https_origin(cls, v: str) -> str:
        if not v:
            return v
        parts = urlsplit(v)
        if (parts.scheme != "https" or not parts.hostname or parts.path not in ("", "/")
                or parts.query or parts.fragment or parts.username or parts.password):  # fmt: skip
            raise ValueError("public_url_invalid")
        try:
            parts.port  # noqa: B018 — raises on a bad port
        except ValueError as exc:
            raise ValueError("public_url_invalid") from exc
        return f"https://{parts.netloc.lower()}"

    @field_validator("blocked")
    @classmethod
    def _addresses(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        out: list[str] = []
        for item in v:
            ip = canonical_ip(item)
            if ip is None:
                raise ValueError("blocked_peer_invalid")
            if str(ip) not in out:
                out.append(str(ip))
        return tuple(out)

    def public_host(self) -> str | None:
        """The host[:port] a trusted proxy must forward, or None when no public address is set."""
        return urlsplit(self.public_url).netloc if self.public_url else None


class ServiceTicketsCfg(_Strict):
    """The server-wide default for every project that does not set its own: whether the lead
    may bring agents in without the user confirming (off unless the owner turns it on)."""

    lead_may_add_agents: bool = False


LeadAddSource = Literal["server", "project", "conversation"]


def lead_may_add(
    server: bool, project: bool | None, conversation: bool | None
) -> tuple[bool, LeadAddSource]:
    """Whether the lead may add agents, and which setting decided it: the most specific one
    that is set (conversation, then project, then the server)."""
    if conversation is not None:
        return conversation, "conversation"
    if project is not None:
        return project, "project"
    return server, "server"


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
    access: AccessCfg = AccessCfg()
    tickets: ServiceTicketsCfg = ServiceTicketsCfg()

    def accepted_origins(self) -> tuple[str, ...]:
        """Extra origins for live connections and terminals: ``allowed_origins`` and the public
        address (015 FR-023)."""
        extra = (self.access.public_url,) if self.access.public_url else ()
        return tuple(dict.fromkeys((*self.allowed_origins, *extra)))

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
    """The first problem: its code, the model's location as ``detail`` (as before) and, as
    ``loc``, the field it is about (a whole-model check's own field added, ``_At``)."""
    err = exc.errors()[0]
    loc = ".".join(str(p) for p in err["loc"])
    msg = str(err.get("msg", ""))
    code = msg.removeprefix("Value error, ") if msg.startswith("Value error, ") else err["type"]
    cause = cast(dict[str, object], err.get("ctx") or {}).get("error")
    extra = cause.loc if isinstance(cause, _At) else ()
    return ConfigError(code, loc, (*err["loc"], *extra))


def _read_toml(path: Path) -> dict[str, object]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError("config_not_found", str(path)) from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError("config_invalid_toml", str(exc)) from exc


def validate_workspace(data: object, locs: paths.Locations | None = None) -> Workspace:
    """A project definition from plain data, through every validator, as a file is loaded: a
    ConfigError with the first problem's stable code (``service.manage`` and the CLI share it)."""
    context = {LOCATIONS_CONTEXT: locs} if locs is not None else None
    try:
        return Workspace.model_validate(data, context=context)
    except ValidationError as exc:
        raise _first_code(exc) from exc


def load_workspace(path: Path, locs: paths.Locations | None = None) -> Workspace:
    """With ``locs``, a lead folder inside Rubban's own folders is refused here too."""
    return validate_workspace(_read_toml(path), locs)


def validate_service(data: object) -> Service:
    """Service settings from plain data (a file, or an edit of one, 015): a ConfigError with
    the first problem's stable code."""
    try:
        return Service.model_validate(data)
    except ValidationError as exc:
        raise _first_code(exc) from exc


def load_service(path: Path) -> Service:
    if not path.exists():
        return Service()
    return validate_service(_read_toml(path))


def dump_workspace(ws: Workspace) -> str:
    data = ws.model_dump(mode="json", by_alias=True, exclude_none=True)
    # Keep the file tidy: drop default-valued member flags. Times are written as TOML times.
    for m, member in zip(data["members"], ws.members, strict=True):
        for flag in ("bypass_permissions", "brief", "worktrees"):
            if not m.get(flag):
                m.pop(flag, None)
        if member.archived_at is not None:
            m["archived_at"] = member.archived_at
    if not data["members"]:
        data.pop("members")
    if ws.archived_at is not None:
        data["archived_at"] = ws.archived_at
    for key in ("inherit", "detected", "overlap_confirmed"):  # 012: empty is the default
        if not data["lead"].get(key):
            data["lead"].pop(key, None)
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


def new_member_id(taken: Sequence[str | None] = ()) -> str:
    """A fresh member id (012 R1): 12 random lowercase letters and digits, not in ``taken``."""
    while True:
        mid = "".join(secrets.choice(_ID_ALPHABET) for _ in range(MEMBER_ID_LEN))
        if mid not in taken:
            return mid


def with_ids(ws: Workspace) -> Workspace:
    """``ws`` with an id for every member that has none. Existing ids are never changed."""
    if all(m.id is not None for m in ws.members):
        return ws
    taken: list[str | None] = [m.id for m in ws.members]
    members: list[Member] = []
    for m in ws.members:
        if m.id is None:
            m = m.model_copy(update={"id": new_member_id(taken)})
            taken.append(m.id)
        members.append(m)
    return ws.model_copy(update={"members": tuple(members)})


def save_workspace(locs: paths.Locations, ws: Workspace) -> Path:
    """Write the project file. Members without an id get one (``with_ids``); the caller that
    needs the ids in memory reloads the file or calls ``with_ids`` itself first."""
    paths.check_locations(locs, ws.protected_roots())
    check_lead_folder(locs, ws)
    target = locs.workspaces / f"{ws.name}.toml"
    paths.write_private_file(target, dump_workspace(with_ids(ws)).encode("utf-8"))
    return target


def prefix_clashes(workspaces: Sequence[Workspace]) -> dict[str, list[str]]:
    """Prefixes used by more than one project, each with the projects using it. A reference must
    name one ticket (FR-003); the historical prefixes in the state database are checked by the
    commands that change a prefix."""
    by_prefix: dict[str, list[str]] = {}
    for ws in workspaces:
        by_prefix.setdefault(ws.ticket_prefix, []).append(ws.name)
    return {p: names for p, names in by_prefix.items() if len(names) > 1}


def list_workspaces(locs: paths.Locations, include_archived: bool = False) -> list[str]:
    """Project names, archived ones only with ``include_archived`` (012 FR-021). A file that
    cannot be loaded is still listed, so the commands that report it can name it."""
    if not locs.workspaces.is_dir():
        return []
    names = sorted(p.stem for p in locs.workspaces.glob("*.toml"))
    if include_archived:
        return names
    return [n for n in names if not _archived(locs.workspaces / f"{n}.toml")]


def every_protected_root(locs: paths.Locations, *, skip_unreadable: bool) -> list[Path]:
    """Every project's root and members, archived projects' too: their folders stay protected
    (Constitution II, 012 FR-021). The one list Rubban's own folders are checked against before
    anything spanning projects creates them. A definition that cannot be read is left out with
    ``skip_unreadable`` (its roots are unknown either way, and e.g. the board must still start
    so the owner can fix it); otherwise its ConfigError is raised for the caller to refuse."""
    roots: list[Path] = []
    for name in list_workspaces(locs, include_archived=True):
        try:
            roots += load_workspace(locs.workspaces / f"{name}.toml").protected_roots()
        except ConfigError:
            if not skip_unreadable:
                raise
    return roots


def _archived(path: Path) -> bool:
    try:
        return load_workspace(path).archived_at is not None
    except ConfigError, OSError:
        return False
