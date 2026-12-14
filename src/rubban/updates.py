"""App updates from the project's public release page (017; research U1-U8, data-model.md).

What lives here is shared by the desktop app (the only process that asks the release page) and
the service (the board's view): the settings file ``<config>/updates.toml``, the state file
``<state>/updates.json``, the request file ``<state>/updates-request``, choosing a release, and
checking a downloaded file. Mirrors ``rust/crates/rubban-core/src/updates.rs``; keep the two in
step (names, rules and file formats, so either port reads the other's files).

The settings are a file of their own, never a table in ``rubban.toml``: that file refuses keys it
doesn't know, so an older app after a rollback would stop reading its config.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import os
import re
import secrets
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, cast

import httpx

from rubban import paths
from rubban.config import service_file
from rubban.config.models import ConfigError

# The releases API of the project's own public repository (research U1).
RELEASES_API = "https://api.github.com/repos/IbdaaSolutions/rubban/releases"  # private-data: allow
# Every release page and download starts with this.
RELEASES_PAGE = "https://github.com/IbdaaSolutions/rubban/releases/"  # private-data: allow
# A file larger than this is never offered or downloaded (300 MB).
MAX_FILE_BYTES = 300 * 1024 * 1024
# The only header a check sends besides what any client sends.
USER_AGENT = "rubban"
CHECK_TIMEOUT = 10.0  # seconds
SUMS_FILE = "SHA256SUMS"
MAX_NOTES_BYTES = 32 * 1024  # 018 FR-004: the most of a release's notes kept


def cut_notes(notes: str) -> tuple[str, bool]:
    """``notes`` cut to MAX_NOTES_BYTES of UTF-8 at a character boundary, and whether it was."""
    raw = notes.encode()
    if len(raw) <= MAX_NOTES_BYTES:
        return notes, False
    return raw[:MAX_NOTES_BYTES].decode(errors="ignore"), True


_MAX_U64 = 2**64 - 1
_MAX_U32 = 2**32 - 1

# --- settings -------------------------------------------------------------------------------


class WhenFound(StrEnum):
    NOTIFY = "notify"
    DOWNLOAD = "download"
    INSTALL_NEXT_START = "install_next_start"


class Channel(StrEnum):
    STABLE = "stable"
    PRERELEASE = "prerelease"


@dataclass(slots=True)
class Settings:
    """``<config>/updates.toml``. ``check is None`` means the user hasn't been asked: off."""

    check: bool | None = None
    when_found: WhenFound = WhenFound.NOTIFY
    channel: Channel = Channel.STABLE
    skipped: str | None = None

    def checks_on(self) -> bool:
        return self.check is True

    @classmethod
    def from_value(cls, v: object) -> Settings:
        """From plain data (the file, or the board's body merged over the current settings).
        Unknown keys are ignored; a known key with a wrong value raises
        ``ConfigError("invalid_value", key)``."""

        def bad(k: str) -> ConfigError:
            return ConfigError("invalid_value", k, (k,) if k else ())

        if not isinstance(v, dict):
            raise bad("")
        o = cast(dict[str, object], v)
        check = o.get("check")
        if check is not None and not isinstance(check, bool):
            raise bad("check")

        def word[E: StrEnum](k: str, kind: type[E], default: E) -> E:
            raw = o.get(k)
            if raw is None:
                return default
            if not isinstance(raw, str):
                raise bad(k)
            try:
                return kind(raw)
            except ValueError:
                raise bad(k) from None

        when_found = word("when_found", WhenFound, WhenFound.NOTIFY)
        channel = word("channel", Channel, Channel.STABLE)
        raw_skip = o.get("skipped")
        skipped: str | None = None
        if raw_skip is not None and raw_skip != "":
            parsed = Version.parse(raw_skip) if isinstance(raw_skip, str) else None
            if parsed is None:
                raise bad("skipped")
            skipped = parsed.text()  # canonical, never the raw text (a newline broke the TOML)
        return cls(check, when_found, channel, skipped)

    def to_value(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "when_found": str(self.when_found),
            "channel": str(self.channel),
            "skipped": self.skipped,
        }

    def to_toml(self) -> str:
        out = "# Rubban app updates (docs/desktop.md). Written by Rubban.\n"
        if self.check is not None:
            out += f"check = {'true' if self.check else 'false'}\n"
        out += f'when_found = "{self.when_found.value}"\n'
        out += f'channel = "{self.channel.value}"\n'
        if self.skipped is not None:
            out += f'skipped = "{self.skipped}"\n'
        return out


def settings_path(locs: paths.Locations) -> Path:
    return locs.config / "updates.toml"


def _read_settings(path: Path) -> Settings:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Settings()
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError("unreadable") from exc
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError("invalid_toml") from exc
    return Settings.from_value(data)


def _read_settings_lenient(path: Path) -> Settings:
    """A file with a wrong value, read key by key: every valid key is kept, the bad ones dropped.
    Only for writing, so a hand-edit typo doesn't also lose ``check`` (the first-start answer)."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, tomllib.TOMLDecodeError:
        return Settings()
    keep: dict[str, object] = {}
    for k, val in data.items():
        try:
            Settings.from_value({k: val})
        except ConfigError:
            continue
        keep[k] = val
    try:
        return Settings.from_value(keep)
    except ConfigError:
        return Settings()


def load_settings(locs: paths.Locations) -> Settings:
    """The settings; raises ``ConfigError`` (``unreadable``, ``invalid_toml`` or
    ``invalid_value``) for a file that can't be read or holds a wrong value. Callers treat an
    error as checks off and show the code."""
    return _read_settings(settings_path(locs))


def update_settings(locs: paths.Locations, change: Callable[[Settings], object]) -> Settings:
    """Change the settings (``change`` edits them in place) under the lock ``rubban.toml`` edits
    use, and write them owner-only and atomically. A file with a wrong value keeps its valid
    keys; one that can't be read or parsed is replaced by the change applied to the defaults.
    The result must pass the strict parser (a ``skipped`` with a quote or a newline never reaches
    the TOML): ``ConfigError`` otherwise, raised by it or by ``change``, and nothing is written.
    Blocking: call it off the event loop."""
    path = settings_path(locs)
    with service_file.one_writer(path):
        try:
            s = _read_settings(path)
        except ConfigError:
            s = _read_settings_lenient(path)
        change(s)
        valid = Settings.from_value(s.to_value())
        paths.write_private_file(path, valid.to_toml().encode("utf-8"))
    return valid


def apply_settings(locs: paths.Locations, changes: dict[str, object]) -> Settings:
    """The board's change: ``changes`` over the settings read inside the lock, validated
    strictly, then written. ``ConfigError("invalid_value", key)`` writes nothing; ``check: null``
    is refused (the board can't un-ask)."""

    def put(cur: Settings) -> None:
        if "check" in changes and changes["check"] is None:
            raise ConfigError("invalid_value", "check", ("check",))
        new = Settings.from_value({**cur.to_value(), **changes})
        cur.check, cur.when_found, cur.channel, cur.skipped = (
            new.check, new.when_found, new.channel, new.skipped
        )  # fmt: skip

    return update_settings(locs, put)


# --- state and requests ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Offer:
    version: str
    prerelease: bool
    notes_url: str
    notes: str | None = None  # 018: the release's own notes (Markdown), none in 0.1.6 files
    notes_cut: bool = False
    file_name: str | None = None
    file_url: str | None = None
    file_size: int | None = None
    digest: str | None = None
    sums_url: str | None = None


@dataclass(frozen=True, slots=True)
class Pending:
    version: str
    path: str
    verified: bool
    signed_by_team: bool


@dataclass(frozen=True, slots=True)
class InstallResult:
    # `failed` or `rolled_back`; `downloading` or `installing` while the Rust app works (Python
    # never writes those, and passes every value through unchanged).
    state: str
    reason: str | None = None
    version: str | None = None  # the version that failed: never retried on its own
    # 018: the step (download, verify, unpack, check, swap, restart) and bytes while downloading
    step: str | None = None
    done: int | None = None
    total: int | None = None


@dataclass(frozen=True, slots=True)
class State:
    """``<state>/updates.json``, written only by the desktop app (data-model.md)."""

    checked_at: str | None = None
    result: str | None = None  # up_to_date, available, failed or off
    failure: str | None = None  # network, timeout, limited or bad_answer
    installed: str = ""
    offered: Offer | None = None
    pending: Pending | None = None
    install: InstallResult | None = None
    app_pid: int | None = None
    app: str = ""  # rust-macos, python-macos, python-deb or python-clone
    can_install: bool = False

    def to_json(self) -> dict[str, Any]:
        """The Rust port's serde output: every key present, null for none."""
        return dataclasses.asdict(self)


class _Bad(ValueError):
    pass


_MISSING = object()


def _req[T](o: dict[str, object], k: str, kind: type[T]) -> T:
    v = o.get(k, _MISSING)
    if not _is(v, kind):
        raise _Bad(k)
    return cast(T, v)


def _opt[T](o: dict[str, object], k: str, kind: type[T]) -> T | None:
    v = o.get(k)
    if v is None:
        return None
    if not _is(v, kind):
        raise _Bad(k)
    return cast(T, v)


def _is(v: object, kind: type) -> bool:
    if kind is int:  # an unsigned integer, never a bool
        return type(v) is int and 0 <= v <= _MAX_U64
    return isinstance(v, kind) and not (kind is not bool and isinstance(v, bool))


def _obj(v: object) -> dict[str, object]:
    if not isinstance(v, dict):
        raise _Bad("object")
    return cast(dict[str, object], v)


def _offer_from(v: object) -> Offer | None:
    if v is None:
        return None
    o = _obj(v)
    return Offer(
        version=_req(o, "version", str),
        prerelease=_req(o, "prerelease", bool),
        notes_url=_req(o, "notes_url", str),
        notes=_opt(o, "notes", str),
        notes_cut=_req(o, "notes_cut", bool) if "notes_cut" in o else False,
        file_name=_opt(o, "file_name", str),
        file_url=_opt(o, "file_url", str),
        file_size=_opt(o, "file_size", int),
        digest=_opt(o, "digest", str),
        sums_url=_opt(o, "sums_url", str),
    )


def _pending_from(v: object) -> Pending | None:
    if v is None:
        return None
    o = _obj(v)
    return Pending(
        version=_req(o, "version", str),
        path=_req(o, "path", str),
        verified=_req(o, "verified", bool),
        signed_by_team=_req(o, "signed_by_team", bool),
    )


def _install_from(v: object) -> InstallResult | None:
    if v is None:
        return None
    o = _obj(v)
    return InstallResult(
        state=_req(o, "state", str),
        reason=_opt(o, "reason", str),
        version=_opt(o, "version", str),
        step=_opt(o, "step", str),
        done=_opt(o, "done", int),
        total=_opt(o, "total", int),
    )


def state_from_json(v: object) -> State | None:
    """The state from its JSON, or None when a field the Rust reader requires is missing or of
    the wrong type (so both ports accept and refuse the same files)."""
    try:
        o = _obj(v)
        pid = _opt(o, "app_pid", int)
        if pid is not None and pid > _MAX_U32:
            raise _Bad("app_pid")
        return State(
            checked_at=_opt(o, "checked_at", str),
            result=_opt(o, "result", str),
            failure=_opt(o, "failure", str),
            installed=_req(o, "installed", str),
            offered=_offer_from(o.get("offered")),
            pending=_pending_from(o.get("pending")),
            install=_install_from(o.get("install")),
            app_pid=pid,
            app=_req(o, "app", str),
            can_install=_req(o, "can_install", bool),
        )
    except _Bad:
        return None


def state_path(locs: paths.Locations) -> Path:
    return locs.state / "updates.json"


def request_path(locs: paths.Locations) -> Path:
    return locs.state / "updates-request"


def work_dir(locs: paths.Locations) -> Path:
    """Where downloads and the install marker live (mode 0700)."""
    return locs.state / "updates"


def read_state(locs: paths.Locations) -> State | None:
    try:
        return state_from_json(json.loads(state_path(locs).read_bytes()))
    except OSError, ValueError:
        return None


def write_state(locs: paths.Locations, state: State) -> None:
    data = json.dumps(state.to_json(), indent=2, ensure_ascii=False)
    paths.write_private_file(state_path(locs), data.encode("utf-8"))


class Request(StrEnum):
    CHECK = "check"
    INSTALL = "install"


def put_request(locs: paths.Locations, r: Request) -> None:
    """Leave a request for the desktop app; a newer one replaces an older one."""
    paths.write_private_file(request_path(locs), r.value.encode("utf-8"))


def peek_request(locs: paths.Locations) -> Request | None:
    try:
        text = request_path(locs).read_text(encoding="utf-8").strip()
    except OSError, UnicodeDecodeError:
        return None
    try:
        return Request(text)
    except ValueError:
        return None


def take_request_if(locs: paths.Locations, want: Request) -> bool:
    """Take the request only when it is ``want``: renamed aside first, and put back if what it
    held turned out to be something else (never over a newer request)."""
    if peek_request(locs) is not want:
        return False
    src = request_path(locs)
    taken = src.with_name(f".updates-request.{os.getpid()}.{secrets.token_hex(4)}")
    try:
        src.rename(taken)
    except OSError:
        return False
    try:
        is_want = taken.read_text(encoding="utf-8").strip() == want.value
    except OSError, UnicodeDecodeError:
        is_want = False
    if not is_want:
        with contextlib.suppress(OSError):
            os.link(taken, src)  # fails if a newer request is already there
    with contextlib.suppress(OSError):
        taken.unlink()
    return is_want


def take_request(locs: paths.Locations) -> Request | None:
    """Read and delete the request (the desktop app's poll). The file is first renamed to a
    private name beside it (atomic: a request written after this is a new file)."""
    src = request_path(locs)
    taken = src.with_name(f".updates-request.{os.getpid()}.{secrets.token_hex(4)}")
    try:
        src.rename(taken)
    except OSError:
        return None
    try:
        text = taken.read_text(encoding="utf-8").strip()
    except OSError, UnicodeDecodeError:
        text = None
    finally:
        with contextlib.suppress(OSError):
            taken.unlink()
    try:
        return Request(text) if text is not None else None
    except ValueError:
        return None


# --- versions and releases ------------------------------------------------------------------

_VERSION = re.compile(r"v?([0-9]{1,9})\.([0-9]{1,9})\.([0-9]{1,9})(?:-([0-9A-Za-z.]{1,40}))?")


@dataclass(frozen=True, slots=True)
class Version:
    """``vMAJOR.MINOR.PATCH[-pre]``. A pre-release sorts before its release; two pre-releases
    compare by semver's rules (``_pre_cmp``). ``==`` compares the fields, as Rust's does."""

    nums: tuple[int, int, int]
    pre: str | None = None

    @classmethod
    def parse(cls, text: str) -> Version | None:
        m = _VERSION.fullmatch(text.strip())
        if m is None:
            return None
        return cls((int(m[1]), int(m[2]), int(m[3])), m[4])

    def text(self) -> str:
        a, b, c = self.nums
        return f"{a}.{b}.{c}-{self.pre}" if self.pre is not None else f"{a}.{b}.{c}"

    def cmp(self, other: Version) -> int:
        """-1, 0 or 1, as Rust's ``Ord``."""
        if self.nums != other.nums:
            return -1 if self.nums < other.nums else 1
        if self.pre is None or other.pre is None:
            return (self.pre is None) - (other.pre is None)
        return _pre_cmp(self.pre, other.pre)

    def __lt__(self, other: Version) -> bool:
        return self.cmp(other) < 0

    def __le__(self, other: Version) -> bool:
        return self.cmp(other) <= 0

    def __gt__(self, other: Version) -> bool:
        return self.cmp(other) > 0


def _pre_cmp(a: str, b: str) -> int:
    """Semver pre-release order: dot-separated identifiers, numeric ones as numbers and before
    alphanumeric ones; a shorter list that is a prefix of the other sorts first."""

    def num(s: str) -> int | None:
        if s and all("0" <= c <= "9" for c in s):
            return min(int(s), _MAX_U64)
        return None

    x, y = a.split("."), b.split(".")
    for p, q in zip(x, y, strict=False):
        m, n = num(p), num(q)
        if m is not None and n is not None:
            o = (m > n) - (m < n)
        elif m is not None:
            o = -1
        elif n is not None:
            o = 1
        else:
            o = (p > q) - (p < q)
        if o:
            return o
    return (len(x) > len(y)) - (len(x) < len(y))


class AppKind(StrEnum):
    """Which app is asking: it decides which file of a release is its own (research U2)."""

    RUST_MACOS = "rust-macos"
    PYTHON_MACOS = "python-macos"
    PYTHON_DEB = "python-deb"
    PYTHON_CLONE = "python-clone"  # installed from a clone: no file, only a next step to show

    def file_name(self, version: str) -> str | None:
        match self:
            case AppKind.RUST_MACOS:
                return f"Rubban-Rust-{version}-macos-arm64.zip"
            case AppKind.PYTHON_MACOS:
                return f"Rubban-{version}-macos-arm64.zip"
            case AppKind.PYTHON_DEB:
                return f"rubban_{version}_amd64.deb"
            case AppKind.PYTHON_CLONE:
                return None


@dataclass(frozen=True, slots=True)
class Asset:
    name: str
    url: str
    size: int
    digest: str | None = None


@dataclass(frozen=True, slots=True)
class Release:
    tag: str
    draft: bool
    prerelease: bool
    notes_url: str
    assets: tuple[Asset, ...] = field(default_factory=tuple)
    notes: str | None = None

    @classmethod
    def from_api(cls, v: object) -> Release | None:
        """One release from the API's JSON; None when a field this needs is missing."""
        try:
            o = _obj(v)
            raw_assets = o.get("assets")
            if not isinstance(raw_assets, list):
                return None
            assets: list[Asset] = []
            for item in cast(list[object], raw_assets):
                try:
                    a = _obj(item)
                    digest = a.get("digest")
                    assets.append(
                        Asset(
                            name=_req(a, "name", str),
                            url=_req(a, "browser_download_url", str),
                            size=_req(a, "size", int),
                            digest=digest if isinstance(digest, str) else None,
                        )
                    )
                except _Bad:
                    continue
            return cls(
                tag=_req(o, "tag_name", str),
                draft=_req(o, "draft", bool),
                prerelease=_req(o, "prerelease", bool),
                notes_url=_req(o, "html_url", str),
                assets=tuple(assets),
                notes=_notes_of(o.get("body")),
            )
        except _Bad:
            return None


def _notes_of(body: object) -> str | None:
    """The release's notes; none when empty (an answer with invalid text is refused before)."""
    return body if isinstance(body, str) and body.strip() else None


def _usable_asset(r: Release, name: str, version: str) -> Asset | None:
    url = f"{RELEASES_PAGE}download/v{version}/{name}"
    return next(
        (a for a in r.assets if a.name == name and a.url == url and a.size <= MAX_FILE_BYTES),
        None,
    )


def choose(
    releases: list[Release], installed: str, settings: Settings, app: AppKind
) -> Offer | None:
    """The newest release worth offering to ``app`` at ``installed``, or None (FR-005,
    research U2, U8)."""
    have = Version.parse(installed)
    if have is None:
        return None
    skipped = Version.parse(settings.skipped) if settings.skipped is not None else None
    best: tuple[Version, Offer] | None = None
    for r in releases:
        if r.draft or r.notes_url != f"{RELEASES_PAGE}tag/{r.tag}":
            continue
        v = Version.parse(r.tag)
        if v is None:
            continue
        if settings.channel == Channel.STABLE and (r.prerelease or v.pre is not None):
            continue
        if v <= have or v == skipped or (best is not None and v <= best[0]):
            continue
        text = v.text()
        sums = _usable_asset(r, SUMS_FILE, text)
        if sums is None:
            continue
        name = app.file_name(text)
        own: Asset | None = None
        if name is not None:
            own = _usable_asset(r, name, text)
            if own is None:
                continue
        notes, cut = cut_notes(r.notes) if r.notes is not None else (None, False)
        offer = Offer(
            version=text,
            prerelease=r.prerelease,
            notes_url=r.notes_url,
            notes=notes,
            notes_cut=cut,
            file_name=own.name if own else None,
            file_url=own.url if own else None,
            file_size=own.size if own else None,
            digest=own.digest if own else None,
            sums_url=sums.url,
        )
        best = (v, offer)
    return best[1] if best else None


# --- checking a file ------------------------------------------------------------------------


class VerifyError(StrEnum):
    UNREADABLE = "unreadable"
    NOT_LISTED = "not_listed"
    MISMATCH = "mismatch"


def sha256_file(path: Path) -> str | None:
    h = hashlib.sha256()
    try:
        with path.open("rb") as f:
            while chunk := f.read(1 << 16):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def _sums_line(line: str) -> tuple[str, str] | None:
    """``line`` split at its first whitespace character (Rust's ``split_once``)."""
    for i, ch in enumerate(line):
        if ch.isspace():
            return line[:i], line[i + 1 :]
    return None


def verify_sha256(
    path: Path, sums_text: str, file_name: str, api_digest: str | None
) -> VerifyError | None:
    """None when the file's SHA-256 equals its line in ``SHA256SUMS`` and, when the API gave a
    ``sha256:`` one, its ``digest`` (research U3); otherwise why not. An API digest of any other
    kind is ignored."""
    listed: str | None = None
    for raw in sums_text.split("\n"):
        parts = _sums_line(raw.removesuffix("\r"))
        if parts is not None and parts[1].strip().lstrip("*") == file_name:
            listed = parts[0].lower()
            break
    if listed is None:
        return VerifyError.NOT_LISTED
    actual = sha256_file(path)
    if actual is None:
        return VerifyError.UNREADABLE
    if actual != listed:
        return VerifyError.MISMATCH
    digest = api_digest or ""
    if digest.startswith("sha256:") and digest.removeprefix("sha256:").lower() != actual:
        return VerifyError.MISMATCH
    return None


# --- asking the release page ----------------------------------------------------------------


class Failure(StrEnum):
    """Why a check failed: a code shown through i18n, never response text."""

    NETWORK = "network"
    TIMEOUT = "timeout"
    LIMITED = "limited"
    BAD_ANSWER = "bad_answer"


class CheckFailed(Exception):
    def __init__(self, failure: Failure) -> None:
        super().__init__(failure.value)
        self.failure = failure


class _NotHttps(httpx.TransportError):
    pass


def _https_only(request: httpx.Request) -> None:
    """Every hop, redirects included: HTTPS only, and no cookie a redirect might carry on."""
    if request.url.scheme != "https":
        raise _NotHttps("https only", request=request)
    request.headers.pop("Cookie", None)


def client(timeout: float, follow_redirects: bool) -> httpx.Client:
    """The client every request to the release host uses: HTTPS only, ``User-Agent: rubban``
    and nothing about the user. A check follows no redirect; downloads (which redirect once)
    follow a few at most."""
    return httpx.Client(
        headers={"User-Agent": USER_AGENT},
        follow_redirects=follow_redirects,
        max_redirects=5,
        timeout=timeout,
        event_hooks={"request": [_https_only]},
    )


# A check's answer is about 10 KB; anything over this is not the release page's.
MAX_ANSWER_BYTES = 1024 * 1024


def _read_answer(resp: httpx.Response, deadline: float) -> bytes:
    """The body, at most ``MAX_ANSWER_BYTES``, by ``deadline`` (a ``time.monotonic`` value)."""
    raw = bytearray()
    for chunk in resp.iter_bytes():
        raw += chunk
        if len(raw) > MAX_ANSWER_BYTES:
            raise CheckFailed(Failure.BAD_ANSWER)
        if time.monotonic() > deadline:
            raise CheckFailed(Failure.TIMEOUT)
    return bytes(raw)


def fetch_releases(channel: Channel) -> list[Release]:
    """One anonymous request for the releases of the chosen channel (research U1). Raises
    ``CheckFailed``. No redirect is followed (one is ``bad_answer``); the whole check, body
    included, has ``CHECK_TIMEOUT`` and at most ``MAX_ANSWER_BYTES``."""
    url = f"{RELEASES_API}/latest" if channel == Channel.STABLE else f"{RELEASES_API}?per_page=10"
    deadline = time.monotonic() + CHECK_TIMEOUT
    try:
        # A proxy setting httpx can't use fails here (ImportError, ValueError): Rust's `network`.
        http = client(CHECK_TIMEOUT, follow_redirects=False)
    except Exception:
        raise CheckFailed(Failure.NETWORK) from None
    try:
        with http as c, c.stream("GET", url) as resp:
            if resp.status_code in (403, 429):
                raise CheckFailed(Failure.LIMITED)
            if not resp.is_success:
                raise CheckFailed(Failure.BAD_ANSWER)  # a redirect too: the check follows none
            raw = _read_answer(resp, deadline)
    except httpx.TimeoutException:
        raise CheckFailed(Failure.TIMEOUT) from None
    except httpx.HTTPError:
        raise CheckFailed(Failure.NETWORK) from None
    try:
        body: object = json.loads(raw)
        # A lone surrogate anywhere: refused like the Rust port's JSON reader does.
        json.dumps(body, ensure_ascii=False).encode()
    except ValueError:  # UnicodeEncodeError is one
        raise CheckFailed(Failure.BAD_ANSWER) from None
    if isinstance(body, list):
        items = cast(list[object], body)
    elif isinstance(body, dict):
        items = [cast(object, body)]
    else:
        raise CheckFailed(Failure.BAD_ANSWER)
    releases = [r for r in map(Release.from_api, items) if r is not None]
    if not releases and items:
        raise CheckFailed(Failure.BAD_ANSWER)  # an answer of another shape is not "up to date"
    return releases


def check_due(state: State, every: timedelta) -> bool:
    """``every`` of wall-clock time since the last check. A time that can't be read is due, and
    so is one in the future (a clock that moved backwards)."""
    try:
        at = datetime.fromisoformat(state.checked_at or "")
    except ValueError:
        return True
    if at.tzinfo is None:
        return True
    since = datetime.now(UTC) - at
    return since < timedelta(0) or since >= every


def drop_stale(state: State, installed: str) -> State:
    """``state`` without an offer, a pending download or an install result that is not about a
    version newer than ``installed`` (after a manual upgrade, or a check that failed). An install
    result that names no version goes too."""
    have = Version.parse(installed)
    if have is None:
        return state

    def newer(v: str) -> bool:
        parsed = Version.parse(v)
        return parsed is not None and parsed > have

    offered = state.offered if state.offered and newer(state.offered.version) else None
    pending = state.pending if state.pending and newer(state.pending.version) else None
    inst = state.install
    install = inst if inst and inst.version is not None and newer(inst.version) else None
    result = state.result
    if offered is None and result == "available":
        result = "up_to_date"
    return dataclasses.replace(
        state, offered=offered, pending=pending, install=install, result=result
    )


def check(prev: State, installed: str, settings: Settings, app: AppKind, now: str) -> State:
    """Ask the release page and return the state a check leaves (the caller writes it)."""
    st = dataclasses.replace(prev, checked_at=now, installed=installed, app=app.value)
    if Version.parse(installed) is None:
        return dataclasses.replace(st, result="failed", failure=Failure.BAD_ANSWER.value)
    try:
        releases = fetch_releases(settings.channel)
    except CheckFailed as exc:
        st = drop_stale(st, installed)
        return dataclasses.replace(st, result="failed", failure=exc.failure.value)
    offered = choose(releases, installed, settings, app)
    pending = st.pending
    if pending is not None and (offered is None or offered.version != pending.version):
        pending = None
    st = dataclasses.replace(
        st,
        failure=None,
        offered=offered,
        result="available" if offered is not None else "up_to_date",
        pending=pending,
    )
    return drop_stale(st, installed)  # a no-op here: kept so both branches end the same way
