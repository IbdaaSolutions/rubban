"""Liveness from tmux, plus optional pane-text extras (research R4, R6, R9, E8, E17).

Hooks cannot report a crash, so every few seconds the reconciler checks each Rubban-started
pane. A dead pane is Offline whatever the last hook said. Two optional, isolated extras read
pane text — the trust dialog (E8) and the Remote Control link (E17) — and simply find nothing
if the format ever changes (Constitution VII). The optional ``claude agents --json`` reader is
not used for state in the MVP; it is undocumented (research 1.9).
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

from rubban import paths
from rubban.config import brief
from rubban.config import models as cfg
from rubban.launch import lock, tmux
from rubban.service import composer, plans
from rubban.store import repo

START_GRACE_SECONDS = 15  # a launch recorded this recently may not have its window yet
SWEEP_SECONDS = 600  # retention sweep over every conversation (FR-006)


def sweep_retention(conn: sqlite3.Connection, locs: paths.Locations) -> int:
    """Apply each project's retention to every conversation it has, read or not (FR-006), so
    old records, their search entries and old plan documents (FR-045) go even when nobody opens
    them and no new message arrives. A project whose config cannot be read is left alone: never
    a default that could delete too much."""
    removed = 0
    with contextlib.suppress(OSError, brief.BriefError):
        brief.sweep_launch_copies(locs, conn)  # copies of the brief for launches that ended
    for row in conn.execute("SELECT DISTINCT workspace FROM conversation").fetchall():
        try:
            h = cfg.load_workspace(locs.workspaces / f"{row['workspace']}.toml").history
        except cfg.ConfigError:
            continue
        for c in conn.execute(
            "SELECT id FROM conversation WHERE workspace = ?", (row["workspace"],)
        ).fetchall():
            removed += repo.prune_conversation(
                conn, c["id"], max_age_days=h.max_age_days, max_messages=h.max_messages
            )
            plans.expire(conn, locs, c["id"], h.max_age_days)
    return removed


_TRUST = re.compile(r"Is this a project you created or one you trust\?|Yes, I trust this folder")


def match_trust_dialog(text: str) -> bool:
    return bool(_TRUST.search(text))


# Remote Control's state, from what Claude Code prints in the conversation (002 research F-rc,
# measured 2026-10-20 on 2.1.304; the exact columns are in composer.RC_ECHO's comment). Turning
# it on with ``/remote-control <name>`` echoes "> /remote-control <name>" at column 0 (">" for its
# prompt mark, U+276F) and, right under it, "  /remote-control is active · … at <its link>",
# indented two spaces. Started with ``--remote-control``, the same line sits near the top of the
# scrollback, with no command above it. Disconnecting from its status panel prints
# "  ⎿  Remote Control disconnected." directly under the "> /remote-control" echo. Only those
# lines, in those places and columns, count: the same words in a reply or in a tool's output are
# conversation text (akhiq review E3, review round 2). The latest decides; a reconnect has a new
# link. The footer's "/rc active" is not used: a custom status line or a narrow terminal hides
# it (measured; docs: remote-control). Optional and isolated (Constitution VII): with no such
# line, the state is unknown, or off only when the whole scrollback shows a session started
# without it; never "on" from its command line (Principle V).
# GUESSED (002 research F-rc): how many non-blank lines from the top of the scrollback the
# startup banner may sit at. Not measured; Claude Code's welcome box sits above it.
_RC_STARTUP_LINES = 30
RC_FULL_HISTORY = 100_000  # first look at a session: all the scrollback tmux still holds
RC_STARTUP_LOOK_SECONDS = 300  # a session started with it: look for its startup banner this long
# While that banner is not seen, the whole scrollback is read again at most this often (about
# every fifth reconcile tick), not on every tick.
RC_FULL_LOOK_EVERY = 10.0
# At most this many whole-scrollback reads in one reconcile tick (akhiq review round 3, W2): at
# service start every running session needs one; the rest wait for the next ticks, unknown until
# then (Principle V). The least recently read go first.
RC_FULL_READS_PER_TICK = 2
# The first line of a session's scrollback: Claude Code's welcome box, whose line reads
# "Claude Code v<version>" (002 research F-rc, measured on 2.1.304). /clear wipes the scrollback
# (CSI 3J, INFERRED), so tmux having dropped nothing is not enough to know the session's start
# is still there; this line must be too.
_WELCOME = re.compile(r"Claude Code v\d+\.\d+")
_WELCOME_LINES = 5  # GUESSED: how many non-blank lines from the top it may sit at


# /clear as Claude Code echoes it at column 0 (measured, 2.1.304: /clear wipes the scrollback,
# prints the welcome box again, then this echo); /reset and /new as its aliases (INFERRED).
_CLEARED = re.compile(r"^\u276f /(?:clear|reset|new)\s*$")


def starts_at_first_line(text: str) -> bool:
    """Whether ``text`` (a whole-scrollback read) holds all the session has printed: it begins
    with the welcome box and no /clear has wiped what came before."""
    lines = text.splitlines()
    top = [ln for ln in lines if ln.strip()][:_WELCOME_LINES]
    return any(_WELCOME.search(ln) for ln in top) and not any(_CLEARED.match(ln) for ln in lines)


@dataclass(frozen=True)
class RcState:
    state: str  # "on", "off" or "unknown"
    url: str | None = None  # this session's own link, from its latest banner
    name: str | None = None  # the title it was given, when Rubban saw it given
    # When the pane last said it (Principle V): the board shows an older reading as unknown.
    # Not part of equality, so a reading that only got newer is no change.
    observed_at: datetime | None = field(default=None, compare=False)
    # Where it comes from: "pane" (what the session printed) or "argv" (what an ended
    # session's command line started it with; `rub status` words that differently).
    source: str = "pane"


def _rc_banner(lines: list[str], i: int, top: int) -> RcState | None:
    """Line ``i`` as Claude Code's "is active" line: with its link, under the command's echo or,
    for a session started with it, among the first ``top`` lines of its scrollback."""
    if not composer.RC_ACTIVE.match(lines[i]):
        return None
    url = composer.RC_URL.search(lines[i])
    if url is None:
        return None
    m = composer.rc_echo_above(lines, i)
    if m is not None:
        return RcState("on", url.group(0), m.group(1))
    if i < top:
        return RcState("on", url.group(0), None)  # its startup banner: named by its argv
    return None


def match_rc_event(text: str, *, startup: bool = False) -> RcState | None:
    """The latest verified Remote Control line in ``text``: turned on (with its link and the
    name typed with it) or disconnected; None when there is neither. ``startup``: ``text`` begins
    at the session's very first line, so a banner near its top is its startup banner."""
    raw = text.splitlines()
    top = 0  # lines above this index are the start of the session's scrollback
    if startup:
        nonblank = [k for k, ln in enumerate(raw) if ln.strip()]
        top = nonblank[_RC_STARTUP_LINES] if len(nonblank) > _RC_STARTUP_LINES else len(raw)
        # And before the conversation begins (the first prompt or reply line): a reply quoting
        # the banner near the top of a session is conversation text, never its startup banner.
        marks = ("\u276f ", "\u23fa")  # a prompt echo or a reply, at column 0
        talk = next((k for k, ln in enumerate(raw) if ln.startswith(marks)), len(raw))
        top = min(top, talk)
    for i in range(len(raw) - 1, -1, -1):
        if composer.rc_disconnect_at(raw, i):
            return RcState("off")
        event = _rc_banner(raw, i, top)
        if event is not None:
            return event
    return None


def read_remote_control(launch: repo.Launch) -> RcState:
    """Remote Control from all the scrollback tmux holds. With no verified line in it: off only
    when tmux still holds the session's very first line (it dropped nothing, and the welcome box
    is at the top: a /clear leaves neither true) and it was not started with Remote Control; else
    unknown (Principle V: never "off" from silence, never "on" from its argv: it may still be
    connecting, or its one-time question may have been declined). Runs tmux only, no database:
    the reconciler calls it off the event loop."""
    full = tmux.capture(launch.tmux_session, launch.tmux_window, history=RC_FULL_HISTORY)
    if full is None:
        return RcState("unknown")
    whole = tmux.history_complete(
        launch.tmux_session, launch.tmux_window
    ) is True and starts_at_first_line(full)
    event = match_rc_event(full, startup=whole)
    if event is not None:
        if event.state == "on" and event.name is None and launch.remote_control:
            return RcState("on", event.url, launch.remote_control_name)
        return event
    if whole and not launch.remote_control:
        return RcState("off")
    return RcState("unknown")


def started_with(launch: repo.Launch) -> RcState:
    """What its own command line chose (D-27). Only for a session that is no longer running
    (``rub status``); a running session's state comes from its pane, never from this."""
    if launch.remote_control:
        return RcState("on", None, launch.remote_control_name, source="argv")
    return RcState("off", source="argv")


@dataclass(frozen=True)
class _Plan:
    """What one tick will read for one launch, decided on the event loop."""

    launch: repo.Launch
    full: bool = False  # may read all its scrollback this tick
    dialog_for: str | None = None  # the pending request whose dialog is to be bound


@dataclass
class _Look:
    """What tmux said for one launch, read off the event loop (tmux only, no database)."""

    plan: _Plan
    windows: list[tmux.Window] | None = None  # None: tmux could not be read
    text: str | None = None  # the last lines of its pane
    full: RcState | None = None  # read_remote_control's reading, when it was read
    screen: str | None = None  # the visible screen, for dialog_for


def _read(plans: list[_Plan]) -> list[_Look]:
    """Every tmux read a tick needs, in one go, on whatever thread calls it. Touches no database
    and no reconciler state, so it can run in a worker thread (akhiq review round 3, W2)."""
    out: list[_Look] = []
    for plan in plans:
        launch, look = plan.launch, _Look(plan)
        out.append(look)
        try:
            look.windows = tmux.windows(launch.tmux_session)
        except tmux.TmuxError:
            continue  # tmux unreadable: record nothing rather than a guess
        if launch.kind == "aux_window":
            continue
        w = next((w for w in look.windows if w.name == launch.tmux_window), None)
        if w is None or w.dead:
            continue
        look.text = tmux.capture(launch.tmux_session, launch.tmux_window)
        if plan.full and look.text is not None and match_rc_event(look.text) is None:
            look.full = read_remote_control(launch)
        if plan.dialog_for is not None:
            look.screen = tmux.capture(launch.tmux_session, launch.tmux_window, history=0)
    return out


@dataclass
class Reconciler:
    conn: sqlite3.Connection
    workspace: str
    on_change: Callable[[str], None] = lambda _launch_id: None
    locs: paths.Locations | None = None  # for the launch locks; tests may leave it out
    # The retention sweep deletes; only the service runs it, never a CLI read such as
    # `rub status` or `rub project list` (akhiq review W5).
    sweep: bool = True
    _swept: float = float("-inf")
    # Remote Control per running session, read from its pane: in memory only, never stored or
    # logged (its link is a per-session address, research E17).
    rc: dict[str, RcState] = field(default_factory=dict[str, RcState])
    now: Callable[[], datetime] = lambda: datetime.now(UTC)  # when a reading was taken
    monotonic: Callable[[], float] = time.monotonic
    # When the whole scrollback was last read per launch (RC_FULL_LOOK_EVERY).
    _full_read: dict[str, float] = field(default_factory=dict[str, float])

    def remote_control(self, launch: repo.Launch) -> RcState:
        """What its pane last said; unknown before Rubban has looked (Principle V)."""
        return self.rc.get(launch.id, RcState("unknown"))

    def remote_control_on(self, launch: repo.Launch) -> bool:
        return self.remote_control(launch).state == "on"

    async def rescan(self, launch: repo.Launch) -> RcState:
        """Read its pane's Remote Control lines again now (before and after the board turns it
        on or off), with the tmux reads off the event loop; returns what it says now, or unknown
        when the pane could not be read (never an earlier reading, of whatever age)."""
        text = await asyncio.to_thread(
            lambda: tmux.capture(launch.tmux_session, launch.tmux_window)
        )
        if text is None:
            return RcState("unknown")
        event = match_rc_event(text)
        # Asked for by a board action, so not throttled like the reconcile ticks.
        if event is None and self._look_further(launch, throttle=False):
            event = await asyncio.to_thread(read_remote_control, launch)
        self._apply_rc(launch, event)
        return self.remote_control(launch)

    def tick(self) -> None:
        """One reconcile, all on this thread (`rub status`, `rub project list`)."""
        plans, asof = self._plan(), self.now()
        self._apply(_read(plans), asof)

    async def tick_async(self) -> None:
        """One reconcile for the service: the database on the event loop, the tmux reads in a
        worker thread, so a slow tmux never holds up the board or the hooks (W2)."""
        plans, asof = self._plan(), self.now()
        looks = await asyncio.to_thread(_read, plans)
        self._apply(looks, asof)

    def _plan(self) -> list[_Plan]:
        repo.forget_ended_dialogs(self.conn)  # e.g. a session that ended while Rubban was down
        repo.release_ended_claims(self.conn)  # no ended launch keeps a folder (002 R4)
        if self.sweep and self.locs is not None and time.monotonic() - self._swept >= SWEEP_SECONDS:
            self._swept = time.monotonic()
            sweep_retention(self.conn, self.locs)
        plans: list[_Plan] = []
        want_full: list[str] = []
        for launch in self._launches():
            if launch.kind == "aux_window":
                plans.append(_Plan(launch))
                continue
            # Before sampling tmux: a start still under way may not have its window yet, and a
            # sample taken first could miss a window created a moment later (Codex review G002).
            if (
                repo.last_liveness(self.conn, launch.id) is None
                and self.locs is not None
                and lock.launch_in_progress(self.locs, launch.workspace, launch.name)
            ):
                continue
            plans.append(_Plan(launch, dialog_for=composer.dialog_wanted(self.conn, launch)))
            if self._wants_full(launch, throttle=True):
                want_full.append(launch.id)
        oldest = sorted(want_full, key=lambda i: self._full_read.get(i, float("-inf")))
        chosen = set(oldest[:RC_FULL_READS_PER_TICK])
        return [replace(p, full=True) if p.launch.id in chosen else p for p in plans]

    def _apply(self, looks: list[_Look], asof: datetime) -> None:
        for look in looks:
            launch = repo.get_launch(self.conn, look.plan.launch.id)
            if launch is None or launch.ended_at is not None:
                continue  # stopped while tmux was being read: its stop recorded what it did
            if launch.kind == "aux_window":
                self._aux(launch, look.windows)
            else:
                self._session(launch, look, asof)

    def _launches(self) -> list[repo.Launch]:
        """``workspace="*"`` reconciles every workspace with running launches (the service is
        one per host); a name limits it to that workspace (``rub status``)."""
        if self.workspace != "*":
            return repo.active_launches(self.conn, self.workspace)
        rows = self.conn.execute(
            "SELECT DISTINCT workspace FROM launch_record WHERE ended_at IS NULL"
        ).fetchall()
        return [lch for r in rows for lch in repo.active_launches(self.conn, r["workspace"])]

    def _session(self, launch: repo.Launch, look: _Look, asof: datetime) -> None:
        if look.windows is None:
            return  # tmux unreadable: record nothing rather than a guess
        never_seen = repo.last_liveness(self.conn, launch.id) is None
        claude = next((w for w in look.windows if w.name == launch.tmux_window), None)
        if claude is None and never_seen and self.locs is None and self._recent(launch):
            return  # no launch locks to consult: a short grace stands in for them
        kind = "pane_alive" if claude is not None and not claude.dead else "pane_dead"
        detail: dict[str, object] = {}
        if claude is not None and claude.dead and claude.exit_status is not None:
            detail["exit_code"] = claude.exit_status
        if repo.last_liveness(self.conn, launch.id) != kind:
            repo.add_observation(
                self.conn, launch_id=launch.id, source="tmux", kind=kind, detail=detail
            )
            self.on_change(launch.id)
        if kind == "pane_dead":
            repo.mark_exited(self.conn, launch.id)  # its leftovers (a brief copy) may go
        if kind == "pane_dead" and (
            repo.current_session(self.conn, launch.id) is not None
            or repo.launch_claims(self.conn, launch.id)
        ):
            self._ended(launch)  # also for deaths recorded before this cleanup existed
        if kind == "pane_alive":
            if look.plan.full and look.text is not None and look.full is not None:
                self._full_read[launch.id] = self.monotonic()
            if look.text is not None:
                self._use_text(launch, look.text, look.full, asof)
            # Bind a pending request to its dialog.
            composer.bind_dialog(self.conn, launch, look.screen, look.plan.dialog_for)
        else:
            repo.forget_all_dialogs(self.conn, launch.id)  # a dead session keeps no command

    @staticmethod
    def _recent(launch: repo.Launch) -> bool:
        return (datetime.now(UTC) - launch.started_at).total_seconds() < START_GRACE_SECONDS

    def _ended(self, launch: repo.Launch) -> None:
        """A session that exited (crash, /exit, killed): its conversation stops, its folder is
        free (FR-012) and it no longer counts as live, so it can be resumed or archived. The
        launch stays recorded, so the card can still show Offline."""
        repo.release_claim(self.conn, launch.id)
        current = repo.current_session(self.conn, launch.id)
        repo.close_launch_sessions(self.conn, launch.id)
        if current is not None and repo.mark_stopped(self.conn, current[0]):
            repo.add_lifecycle_event(self.conn, current[0], "ended", "tmux")
            if launch.launch_mode == "resume" and not any(
                o.kind == "session_started" for o in repo.observations(self.conn, launch.id)
            ):
                # A resume whose session died before it ever started: shown as failed, and
                # Resume is no longer offered (FR-013, SC-007).
                repo.set_resume_failed(self.conn, current[0], "exited_before_start")
                repo.add_lifecycle_event(
                    self.conn, current[0], "resume_failed", "tmux",
                    detail={"reason": "exited_before_start"},
                )  # fmt: skip

    def _pane_text(self, launch: repo.Launch) -> None:
        """Read its pane and use it, all on this thread. The first look reads all the scrollback
        tmux holds (read_remote_control); so do later looks while a session started with Remote
        Control has not yet shown its startup banner."""
        text = tmux.capture(launch.tmux_session, launch.tmux_window)
        if text is None:
            return
        full = None
        if match_rc_event(text) is None and self._look_further(launch):
            full = read_remote_control(launch)
        self._use_text(launch, text, full, None)

    def _use_text(
        self, launch: repo.Launch, text: str, full: RcState | None, asof: datetime | None
    ) -> None:
        """The latest verified Remote Control line on screen decides, else the whole-scrollback
        reading when one was taken. ``asof``: when the tick began; a board action's rescan that
        read the pane since then is newer and stands."""
        seen = (k := self.rc.get(launch.id)) is not None and k.observed_at
        if not (asof is not None and seen and seen > asof):
            event = match_rc_event(text)
            self._apply_rc(launch, event if event is not None else full)
        if launch.claude_session_id is None and match_trust_dialog(text):
            obs = repo.observations(self.conn, launch.id)
            if not any(o.kind == "trust_dialog" for o in obs):
                repo.add_observation(
                    self.conn, launch_id=launch.id, source="pane_text", kind="trust_dialog"
                )
                self.on_change(launch.id)

    def _wants_full(self, launch: repo.Launch, *, throttle: bool) -> bool:
        """Whether to read all the scrollback: on the first look, and, for a session started
        with Remote Control whose banner is not seen yet, at most every RC_FULL_LOOK_EVERY."""
        known = self.rc.get(launch.id)
        if known is not None and not (
            known.state == "unknown"
            and launch.remote_control
            and (self.now() - launch.started_at).total_seconds() < RC_STARTUP_LOOK_SECONDS
        ):
            return False
        last = self._full_read.get(launch.id)
        return not (throttle and last is not None and self.monotonic() - last < RC_FULL_LOOK_EVERY)

    def _look_further(self, launch: repo.Launch, *, throttle: bool = True) -> bool:
        """_wants_full, noting the read as taken now."""
        if not self._wants_full(launch, throttle=throttle):
            return False
        self._full_read[launch.id] = self.monotonic()
        return True

    def _apply_rc(self, launch: repo.Launch, event: RcState | None) -> None:
        """Called after each successful read of the pane: the reading is as of now."""
        known = self.rc.get(launch.id)
        if event is None:
            if known is not None:  # nothing new on screen: what was read before still holds
                self.rc[launch.id] = replace(known, observed_at=self.now())
            return
        event = replace(event, observed_at=self.now())
        if event.state == "on" and event.name is None:
            # Its startup banner has no command above it: the name is the one it started with.
            if known is not None and known.state == "on" and known.url == event.url:
                event = replace(event, name=known.name)
            elif launch.remote_control:
                event = replace(event, name=launch.remote_control_name)
        self.rc[launch.id] = event
        if known != event:
            self.on_change(launch.id)

    def _aux(self, launch: repo.Launch, wins: list[tmux.Window] | None) -> None:
        if wins is None:
            return  # tmux unreadable
        w = next((w for w in wins if w.name == launch.tmux_window), None)
        if w is None or w.dead:
            kind = "pane_dead"
            detail: dict[str, object] = {"exit_code": w.exit_status} if w is not None else {}
        else:
            kind, detail = "pane_alive", {}
        if repo.last_liveness(self.conn, launch.id) != kind:
            repo.add_observation(
                self.conn, launch_id=launch.id, source="tmux", kind=kind, detail=detail
            )
            self.on_change(launch.id)
