"""Remote Control per running launch, from Claude Code's own hook signal (002 research F-rc).

Claude Code sets ``CLAUDE_CODE_BRIDGE_SESSION_ID`` (``session_<id>``, the id in the session's
``https://claude.ai/code/session_<id>`` link) in every hook command's environment while the
session has an active Remote Control connection, and removes it when the connection ends (docs:
env-vars; measured on 2.1.304). ``rub-hook`` forwards it as ``rc_session``. So the state is a
simple mapping: the latest verified hook of a launch says on (with its link) or off; before any
such hook since the service started, unknown (Principle V). After the board asks for a change, the
card says "requested" until a later hook answers.

In memory only: the id is a per-session address on claude.ai, so it is never stored in the
database, written to the spool or logged (Constitution VI, X).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from rubban.hookfwd import RC_SESSION
from rubban.store import repo

LINK = "https://claude.ai/code/"


@dataclass(frozen=True)
class RcState:
    state: str  # "on", "off" or "unknown"
    url: str | None = None  # the session's own claude.ai link, while on
    observed_at: datetime | None = None  # the time of the hook that said it
    source: str | None = None  # "hook:<event>": which hook said it


@dataclass
class RemoteControl:
    """Launch id -> what its latest verified hook said, and what the board asked for since."""

    seen: dict[str, RcState] = field(default_factory=dict[str, RcState])
    asked: dict[str, tuple[str, datetime]] = field(default_factory=dict[str, tuple[str, datetime]])
    # The title a session was given, tied to the connection (its id) it was given for: from the
    # launch's --remote-control=<title>, or the name the board typed with /remote-control.
    titles: dict[str, tuple[str | None, str]] = field(
        default_factory=dict[str, tuple[str | None, str]]
    )
    # Whether the installed Claude Code is one measured to put the id in every hook while
    # connected (versioncheck "bridge_env"). Only then does a hook without it mean "off"; the
    # service wires it to the installed version (app.Board).
    silence_means_off: Callable[[], bool] = lambda: True

    def state(self, launch_id: str) -> RcState:
        return self.seen.get(launch_id, RcState("unknown"))

    def requested(self, launch_id: str) -> str | None:
        """``on`` or ``off`` while a change the board asked for has no later hook yet."""
        asked = self.asked.get(launch_id)
        return asked[0] if asked else None

    def requested_at(self, launch_id: str) -> datetime | None:
        """When the board asked for the change still pending, if any."""
        asked = self.asked.get(launch_id)
        return asked[1] if asked else None

    def observe(self, launch: repo.Launch, event: str, rc_session: object, at: datetime) -> None:
        """One verified, live (never spooled) hook of ``launch``, received at ``at``. A hook older
        than the latest one used never overrides it."""
        known = self.seen.get(launch.id)
        if known is not None and known.observed_at is not None and at < known.observed_at:
            return
        if rc_session is not None and not (
            isinstance(rc_session, str) and RC_SESSION.fullmatch(rc_session)
        ):
            return  # not the documented form: says nothing
        if rc_session is None and event == "SessionStart" and launch.remote_control:
            # Started with --remote-control: at SessionStart its connection may not be up yet
            # (INFERRED, research F-rc), so silence there is not "off".
            return
        if rc_session is None and not self.silence_means_off():
            return  # a Claude Code not measured to send the id: silence says nothing (VII)
        new = (
            RcState("on", LINK + rc_session, at, f"hook:{event}")
            if isinstance(rc_session, str)
            else RcState("off", None, at, f"hook:{event}")
        )
        self.seen[launch.id] = new
        asked = self.asked.get(launch.id)
        cleared = asked is not None and at >= asked[1]
        if cleared:
            del self.asked[launch.id]
        title = self.titles.get(launch.id)
        if cleared and new.state == "off" and title is not None and title[0] is None:
            del self.titles[launch.id]  # the asked-for connection never came
        elif isinstance(rc_session, str):
            if title is not None and title[0] is None:
                if cleared:  # a hook from before the request shows an earlier connection
                    self.titles[launch.id] = (rc_session, title[1])  # the connection it named
            elif title is None and launch.remote_control and launch.remote_control_name:
                self.titles[launch.id] = (rc_session, launch.remote_control_name)

    def request(self, launch_id: str, want: str, at: datetime, title: str | None = None) -> None:
        """The board typed a command asking for ``want`` at ``at``: "requested" until a hook
        received after it says what happened."""
        self.asked[launch_id] = (want, at)
        # The title is tied to the next connection a hook shows, but only when a hook said "off"
        # before the request: from "unknown" the session may already be connected, and that
        # connection is not the one the board named (it is then shown without a name).
        if title is not None and self.state(launch_id).state == "off":
            self.titles[launch_id] = (None, title)

    def title(self, launch_id: str) -> str | None:
        """The title of the connection the latest hook shows, when Rubban knows it."""
        rc, named = self.state(launch_id), self.titles.get(launch_id)
        if rc.state != "on" or rc.url is None or named is None or named[0] is None:
            return None
        return named[1] if rc.url == LINK + named[0] else None

    def doubt(self, launch_id: str) -> None:
        """Something Rubban typed may have changed the connection with no hook to say so: unknown
        until the next hook."""
        self.seen[launch_id] = RcState("unknown")

    def keep_only(self, live: set[str]) -> None:
        """A launch that ended keeps nothing: its claude.ai address leaves memory too."""
        for launch_id in (self.seen.keys() | self.asked.keys() | self.titles.keys()) - live:
            self.seen.pop(launch_id, None)
            self.asked.pop(launch_id, None)
            self.titles.pop(launch_id, None)
