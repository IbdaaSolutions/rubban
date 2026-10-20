"""contracts/service-api.md compose + research E16 guards (FR-052, FR-065, FR-073)."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from rubban import paths
from rubban.config import models as cfg
from rubban.service import composer as comp
from rubban.service import reconcile as rec_mod
from rubban.service.app import create_app
from rubban.service.reconcile import Reconciler
from rubban.store import repo
from tests.contract.conftest import Env, make_env

ARABIC = "رتّب ملفات الإعداد\nثم أخبرني بما تغيّر 4"
PROMPT = "❯ \n"  # Claude Code's input-box marker
DIALOG_MARK = "Do you want to proceed?"
DIALOG_SCREEN = f" {DIALOG_MARK}\n ❯ 1. Yes\n Esc to cancel\n"
SESSION = "rub_demo_api"


class FakeTmux:
    """Records what would reach the session, in order. Like a real input box, a paste shows on
    screen (unless ``echo`` is off, to model a screen that does not show it). ``on_paste``,
    ``on_enter`` and ``on_escape`` set what the screen shows after that key instead."""

    def __init__(
        self, screen: str = PROMPT, *, echo: bool = True, shows: str | None = None
    ) -> None:
        self.events: list[tuple[str, str]] = []
        self.screen = screen
        self.echo = echo
        self.shows = shows  # what the input box shows instead of the text (e.g. a placeholder)
        self.on_paste: Callable[[str], str] | None = None
        self.on_enter: str | None = None
        self.on_escape: str | None = None

    def paste(self, session: str, text: str, window: str = "claude") -> None:
        self.events.append(("paste", text))
        if self.on_paste is not None:
            self.screen = self.on_paste(text)
        elif self.shows is not None:
            self.screen += self.shows
        elif self.echo:
            self.screen += text

    def press_enter(self, session: str, window: str = "claude") -> None:
        self.events.append(("enter", session))
        if self.on_enter is not None:
            self.screen = self.on_enter
        elif DIALOG_MARK in self.screen:
            self.screen = PROMPT  # the dialog closes once answered

    def press_escape(self, session: str, window: str = "claude") -> None:
        self.events.append(("escape", session))
        if self.on_escape is not None:
            self.screen = self.on_escape
        elif DIALOG_MARK in self.screen:
            self.screen = PROMPT

    def press_up(self, session: str, window: str = "claude") -> None:
        self.events.append(("up", session))

    def capture(self, session: str, window: str = "claude", history: int = 200) -> str | None:
        return self.screen

    def kinds(self) -> list[str]:
        return [k for k, _ in self.events]


def patch_tmux(monkeypatch: pytest.MonkeyPatch, fake: FakeTmux) -> None:
    """Every tmux call the composer makes goes to ``fake``, with no real pauses."""
    for name in ("paste", "press_enter", "press_escape", "press_up", "capture"):
        monkeypatch.setattr(comp.tmux, name, getattr(fake, name))
    monkeypatch.setattr(comp, "SETTLE_SECONDS", 0)
    monkeypatch.setattr(comp, "KEY_SETTLE_SECONDS", 0)


def env_with(
    locs: paths.Locations,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    enabled: bool = True,
    fake: FakeTmux | None = None,
) -> tuple[Env, FakeTmux, str]:
    e = make_env(locs, tmp_path, cfg.Service.model_validate({"composer": {"enabled": enabled}}))
    e.client = TestClient(create_app(e.board), base_url="http://testserver")
    fake = fake or FakeTmux()
    patch_tmux(monkeypatch, fake)
    return e, fake, e.login()


def observe(e: Env, *kinds: str, source: str = "hook:x", origin: str | None = None) -> None:
    for kind in kinds:
        repo.add_observation(e.board.conn, launch_id=e.launch_id, source=source, kind=kind,
                             origin=origin if kind == "prompt_submitted" else None)  # fmt: skip


def make_idle(e: Env) -> None:
    observe(e, "session_started")


def make_working(e: Env, *, origin: str = "user") -> None:
    make_idle(e)
    observe(e, "prompt_submitted", "tool_started", origin=origin)


def make_waiting(e: Env) -> None:
    make_working(e)
    observe(e, "permission_requested")


def act(e: Env, csrf: str, verb: str, json: dict[str, object] | None = None) -> httpx.Response:
    """POST a card action (``compose``, ``interrupt``, ``remote-control``, …) as a writer."""
    return e.client.post(f"/api/v1/cards/{e.launch_id}/{verb}", json=json,
                         headers={"x-rubban-csrf": csrf})  # fmt: skip


def compose(e: Env, csrf: str, text: str = ARABIC) -> httpx.Response:
    return act(e, csrf, "compose", {"text": text})


def refused(r: httpx.Response) -> str:
    assert r.status_code == 409, r.text
    return r.json()["error"]["code"]


def card_of(e: Env) -> dict[str, Any]:
    return next(c for c in e.client.get("/api/v1/cards").json()["cards"] if c["id"] == e.launch_id)


def outcomes(e: Env) -> list[tuple[str, str]]:
    rows = e.board.conn.execute("SELECT user_id, outcome FROM composer_entry ORDER BY sent_at")
    return [(r["user_id"], r["outcome"]) for r in rows]


# --- Remote Control as Claude Code reports it (002 research F-rc, measured 2026-10-20) -------

RC_ID = "session_01AbCdEfGhIjKlMnOpQrStUv"
LINK = "https://claude.ai/code/" + RC_ID
RC_OFF = "❯ /remote-control\n  ⎿  Remote Control disconnected.\n"
RC_CONFIRM = " Enable Remote Control?\n ❯ 1. Enable Remote Control\n   2. Never mind\n"


def hook_says(e: Env, rc: str | None, *, event: str = "Stop", at: datetime | None = None) -> None:
    """The session's latest verified hook, as the ingest passes it on: Claude Code's Remote
    Control id in its environment, or none (002 research F-rc)."""
    launch = repo.get_launch(e.board.conn, e.launch_id)
    assert launch is not None
    e.board.remote.observe(launch, event, rc, at or datetime.now(UTC))


def set_state(e: Env, state: str) -> None:
    """The card's lane (``unknown``, ``idle``, ``working``, ``waiting``, ``offline``), then what
    Remote Control's hooks said: ``rc_on``, ``rc_off``, and ``requested`` (off, no later hook);
    ``started_on``: the session was launched with ``--remote-control``."""
    lane, *rc = state.split()
    if "started_on" in rc:
        e.board.conn.execute(
            "UPDATE launch_record SET argv = ? WHERE id = ?",
            (json.dumps(["claude", "--name=api", "--remote-control=api"]), e.launch_id),
        )
    if lane == "offline":
        make_idle(e)
        observe(e, "pane_dead", source="tmux")
    elif lane != "unknown":
        {"idle": make_idle, "working": make_working, "waiting": make_waiting}[lane](e)
    if "rc_on" in rc or "rc_off" in rc:
        hook_says(e, RC_ID if "rc_on" in rc else None)
    if "requested" in rc:
        e.board.remote.request(e.launch_id, "off", datetime.now(UTC))


# --- Every refusal sends nothing (Constitution IV known-bad inputs) ---------------------------

BLOCK_FIELD = {
    "compose": "composer_block_reason",
    "interrupt": "interrupt_block_reason",
    "remote-control": "remote_control_on_block_reason",
    "remote-control/off": "remote_control_off_block_reason",
}
# Measured (2.1.304, 2026-10-20): while a turn runs, a spinner line such as "✻ Brewing…" or
# "✻ Jitterbugging… (6s · ↓ 82 tokens)" sits above the input box; its symbol animates.
WORKING_SCREEN = "✶ Jitterbugging… (6s · ↓ 82 tokens)\n" + PROMPT
# What the session shows once Escape stopped its turn (research E27, measured).
INTERRUPTED_SCREEN = "  ⎿  Interrupted · What should Claude do instead?\n\n" + PROMPT
PICKER = " Which one?\n ❯ 1. Keep it\n   2. Drop it\n"
PLAN_DIALOG = " Would you like to proceed?\n ❯ 1. Yes\n   2. No, keep planning\n"

REFUSALS = [
    ("compose", "waiting", PROMPT, "waiting_on_me"),
    ("compose", "offline", PROMPT, "offline"),
    ("compose", "working", PROMPT, "working"),
    ("compose", "unknown", PROMPT, "unknown"),  # no signal yet
    ("compose", "idle", PROMPT, "composer_disabled"),  # off unless the owner turns it on
    ("interrupt", "waiting", WORKING_SCREEN, "waiting_on_me"),  # Escape would deny it (E27)
    ("interrupt", "idle", WORKING_SCREEN, "not_working"),
    ("interrupt", "working", WORKING_SCREEN, "composer_disabled"),
    # No hook has said so yet, but the screen shows a question: Escape would answer it.
    ("interrupt", "working", DIALOG_SCREEN, "dialog_showing"),
    ("interrupt", "working", WORKING_SCREEN + DIALOG_SCREEN, "dialog_showing"),  # even mid-turn
    # Full review W1: Escape only with the session's own working line on screen. The card says
    # Working, so the refusal says the screen shows no running turn, never that the session
    # had finished (review W-B, Principle V).
    ("interrupt", "working", PROMPT, "no_working_line"),
    # A question with no permission hook and no known dialog phrase (an option picker).
    ("interrupt", "working", PICKER + PROMPT, "dialog_showing"),
    # The plan-approval dialog while a spinner line is still drawn above it (its hook not in
    # yet): Escape would answer "No, keep planning" (review W3, Constitution IV).
    ("interrupt", "working", WORKING_SCREEN.split("\n")[0] + "\n" + PLAN_DIALOG, "dialog_showing"),
    # Claude Code's own conversation marks at column 0 are never its spinner: a reply's first
    # line (U+23FA "Thinking…") or typed input (U+276F "Done…") (review W-A).
    ("interrupt", "working", "⏺ Thinking…\n" + PICKER + PROMPT, "dialog_showing"),
    ("interrupt", "working", "❯ Done…\n" + PROMPT, "no_working_line"),
    ("remote-control", "waiting", PROMPT, "waiting_on_me"),
    ("remote-control", "working", PROMPT, "working"),
    ("remote-control", "idle", PROMPT, "composer_disabled"),
    ("remote-control", "idle rc_on", PROMPT, "already_on"),  # it would open the status panel
    ("remote-control", "idle", DIALOG_SCREEN, "dialog_showing"),
    # Started with Remote Control and no hook yet: most likely on, the command would only open
    # its panel (review I4).
    ("remote-control", "idle started_on", PROMPT, "rc_unknown"),
    ("remote-control/off", "idle rc_off", PROMPT, "not_on"),
    ("remote-control/off", "idle", PROMPT, "rc_unknown"),  # no hook since the service started
    ("remote-control/off", "waiting rc_on", PROMPT, "waiting_on_me"),
    ("remote-control/off", "idle rc_on requested", PROMPT, "rc_requested"),  # no later hook yet
]
SCREEN_ONLY = {"dialog_showing", "no_working_line"}  # seen right before the key, not on the card


@pytest.mark.parametrize(("verb", "state", "screen", "code"), REFUSALS)
def test_refused_and_sends_nothing(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, verb: str, state: str, screen: str, code: str
) -> None:
    disabled = code == "composer_disabled"
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, enabled=not disabled,
                             fake=FakeTmux(screen))  # fmt: skip
    set_state(e, state)
    assert card_of(e)[BLOCK_FIELD[verb]] == (None if code in SCREEN_ONLY else code)
    r = act(e, csrf, verb, {"text": ARABIC} if verb == "compose" else None)
    assert refused(r) == code
    assert fake.events == []
    if disabled:
        assert cfg.Service().composer.enabled is False


# --- Compose ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "shows"),
    [
        (ARABIC, None),
        ("a\tb\nc", None),  # tabs and newlines are fine
        ("line\n" * 40, "[Pasted text #1 +40 lines]"),  # a long paste's placeholder counts
    ],
)
def test_delivers_exact_text_as_one_paste_then_one_enter(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, text: str, shows: str | None
) -> None:
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, fake=FakeTmux(shows=shows))
    make_idle(e)
    r = compose(e, csrf, text)
    assert r.status_code == 202, r.text
    assert fake.events == [("paste", text), ("enter", SESSION)]  # byte-for-byte, once
    assert outcomes(e) == [(e.owner.id, "delivered")]
    row = e.board.conn.execute("SELECT text, chars FROM composer_entry").fetchone()
    assert row["text"] == "" and row["chars"] == len(text)  # the record keeps no text


def _far_above(text: str) -> str:
    return text + "\n" + "\n".join(f"line {i}" for i in range(20)) + "\n" + PROMPT


@pytest.mark.parametrize(
    ("screen", "echo", "on_paste"),
    [
        (DIALOG_SCREEN, True, None),  # E16: Enter would approve the dialog
        # Positive evidence (research R7): an empty or unrecognised screen never gets the Enter.
        ("", False, None),
        ("something unrecognised\n", False, None),
        # Old screen content never counts as proof that this paste landed (research R7, E16).
        ("Earlier: [Pasted text #1 +40 lines]\nUnrecognised UI\n", False, None),
        (f"{ARABIC}\nan earlier copy of the same text\n", False, None),
        # Only the bottom of the visible screen is the input box: text printed high above, or
        # as output above the prompt, is no evidence.
        (PROMPT, False, _far_above),
        ("status\n❯ \n", False, lambda text: f"status\nresult: {text}\n❯ \n"),
    ],
)
def test_no_enter_without_new_evidence_in_the_input_box(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, screen: str, echo: bool, on_paste: Callable[[str], str] | None
) -> None:
    fake = FakeTmux(screen, echo=echo)
    fake.on_paste = on_paste
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, fake=fake)
    make_idle(e)
    assert refused(compose(e, csrf)) == "not_submitted_dialog"
    assert "enter" not in fake.kinds()
    assert outcomes(e)[-1][1] == "failed"


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"text": ""}, "empty_text"),
        ({"text": "   "}, "empty_text"),
        ({}, "empty_text"),
        ({"text": "x" * 8001}, "text_too_long"),
        # An Escape could end the bracketed paste early and turn the rest into keystrokes (and
        # a raw Ctrl-C or CR would act on an app without bracketed paste).
        ({"text": "first\x1b[201~ then keys"}, "control_characters"),
        ({"text": "ctrl-c \x03"}, "control_characters"),
        ({"text": "carriage\rreturn"}, "control_characters"),
        ({"text": "bell\x07"}, "control_characters"),
        ({"text": "c1 \x9b"}, "control_characters"),
    ],
)
def test_bad_text_is_refused_before_anything_is_sent(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, body: dict[str, object], code: str
) -> None:
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    r = act(e, csrf, "compose", body)
    assert r.status_code == 400 and r.json()["error"]["code"] == code
    assert fake.events == []


def test_concurrent_composes_never_interleave(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    c = comp.Composer(e.board.conn, enabled=True)
    launch = repo.get_launch(e.board.conn, e.launch_id)
    assert launch is not None

    async def go() -> None:
        await asyncio.gather(*(c.deliver(e.owner.id, launch, f"text-{i}") for i in range(5)))

    asyncio.run(go())
    assert fake.kinds() == ["paste", "enter"] * 5  # each paste is followed by its own Enter


# --- Interrupt: one Escape for a working session, never while it asks (research E27) --------


@pytest.mark.parametrize(
    ("after", "outcome"),
    [
        (INTERRUPTED_SCREEN, "interrupted"),
        # The Escape went, but the session still shows its work: never reported as stopped.
        (None, "uncertain"),
    ],
)
def test_interrupt_sends_one_escape_to_a_working_session(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, after: str | None, outcome: str
) -> None:
    fake = FakeTmux(WORKING_SCREEN)
    fake.on_escape = after
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, fake=fake)
    make_working(e)
    assert card_of(e)["interrupt_block_reason"] is None
    r = act(e, csrf, "interrupt")
    assert r.status_code == 202 and r.json() == {"outcome": outcome}
    assert fake.events == [("escape", SESSION)]
    # Seen stopped: the turn ends now, as no Stop hook follows an interrupt, and the composer is
    # free for the next instruction. Uncertain: nothing is recorded, the hooks still decide.
    after_card = card_of(e)
    if outcome == "interrupted":
        assert after_card["lane"] == "ready_to_review" and after_card["source"] == "board:interrupt"
        assert after_card["composer_block_reason"] is None
    else:
        assert after_card["lane"] == "working"


def test_interrupt_never_sends_two_escapes_in_a_row(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Escape twice opens Claude Code's rewind picker: a second click waits out the cooldown."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, fake=FakeTmux(WORKING_SCREEN))
    clock = [100.0]
    e.board.composer = comp.Composer(e.board.conn, enabled=True, clock=lambda: clock[0])
    make_working(e)
    assert act(e, csrf, "interrupt").status_code == 202
    # Still Working: no hook has said otherwise yet.
    assert refused(act(e, csrf, "interrupt")) == "already_interrupting"
    assert fake.events == [("escape", SESSION)]
    clock[0] += comp.INTERRUPT_COOLDOWN_SECONDS
    assert act(e, csrf, "interrupt").status_code == 202
    assert fake.events == [("escape", SESSION)] * 2


def test_interrupt_runs_tmux_off_the_event_loop(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Interrupt and Remote Control drive tmux from a worker thread: a slow tmux never holds up
    the board or the hooks (akhiq review W7)."""
    e, fake, _csrf = env_with(locs, tmp_path, monkeypatch, fake=FakeTmux(WORKING_SCREEN))
    make_working(e)
    threads: list[int] = []
    capture = fake.capture

    def recorded(session: str, window: str = "claude", history: int = 200) -> str | None:
        threads.append(threading.get_ident())
        return capture(session, window, history)

    monkeypatch.setattr(comp.tmux, "capture", recorded)
    c = comp.Composer(e.board.conn, enabled=True)
    launch = repo.get_launch(e.board.conn, e.launch_id)
    assert launch is not None

    async def go() -> int:
        await c.interrupt(launch)
        return threading.get_ident()

    loop_thread = asyncio.run(go())
    assert threads and loop_thread not in threads


def test_compose_pastes_nothing_when_the_screen_cannot_be_read(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """No screen to check the paste against: nothing is pasted, and the board says nothing was
    sent, never that the text waits in the input box."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    monkeypatch.setattr(comp.tmux, "capture", lambda *_a, **_k: None)
    assert refused(act(e, csrf, "compose", {"text": "hello"})) == "tmux_failed"
    assert fake.events == []


def test_compose_sends_its_keys_off_the_event_loop(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A board message's paste, screen reads and Enter all run on a worker thread (review W2)."""
    e, fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    threads: list[int] = []
    for name in ("capture", "paste", "press_enter"):
        real = getattr(fake, name)

        def recorded(*a, _real=real, **k):  # type: ignore[no-untyped-def]
            threads.append(threading.get_ident())
            return _real(*a, **k)

        monkeypatch.setattr(comp.tmux, name, recorded)
    c = comp.Composer(e.board.conn, enabled=True)
    launch = repo.get_launch(e.board.conn, e.launch_id)
    assert launch is not None

    async def go() -> tuple[comp.Result, int]:
        return await c.deliver(e.owner.id, launch, "hello"), threading.get_ident()

    result, loop_thread = asyncio.run(go())
    assert result.outcome == "delivered" and fake.kinds() == ["paste", "enter"]
    assert len(threads) >= 4 and loop_thread not in threads


class _ThreadConn:
    """The service's connection, noting the thread of every statement."""

    def __init__(self, conn, threads: list[int]) -> None:  # type: ignore[no-untyped-def]
        self._conn, self._threads = conn, threads

    def execute(self, *a, **k):  # type: ignore[no-untyped-def]
        self._threads.append(threading.get_ident())
        return self._conn.execute(*a, **k)

    def __getattr__(self, name: str):  # type: ignore[no-untyped-def]
        return getattr(self._conn, name)


def test_a_tick_reads_tmux_off_the_event_loop(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """akhiq review round 3, W2: a slow tmux never holds up the board or the hooks; the database
    stays on the event loop's thread."""
    e, _fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    tmux_threads: list[int] = []
    db_threads: list[int] = []

    def noted(fn):  # type: ignore[no-untyped-def]
        def call(*a, **k):  # type: ignore[no-untyped-def]
            tmux_threads.append(threading.get_ident())
            return fn(*a, **k)

        return call

    alive = [rec_mod.tmux.Window("claude", 0, 1, False, None)]
    monkeypatch.setattr(rec_mod.tmux, "windows", noted(lambda session: alive))
    monkeypatch.setattr(rec_mod.tmux, "capture", noted(lambda s, w="claude", history=200: PROMPT))
    rec = Reconciler(_ThreadConn(e.board.conn, db_threads), "demo")  # type: ignore[arg-type]

    async def go() -> int:
        await rec.tick_async()
        return threading.get_ident()

    loop_thread = asyncio.run(go())
    assert tmux_threads and loop_thread not in tmux_threads
    assert db_threads and set(db_threads) == {loop_thread}


def test_the_retention_sweep_runs_off_the_event_loop(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """It deletes old records and files: a worker thread with its own connection (review I15)."""
    e, _fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    swept: list[tuple[int, object]] = []

    def sweep(conn: object, _locs: object) -> int:
        swept.append((threading.get_ident(), conn))
        return 0

    monkeypatch.setattr(rec_mod, "sweep_retention", sweep)
    monkeypatch.setattr(rec_mod.tmux, "windows", lambda session: [])
    rec = Reconciler(e.board.conn, "demo", locs=locs)

    async def go() -> int:
        await rec.tick_async()
        await rec.tick_async()  # not due again yet
        return threading.get_ident()

    loop_thread = asyncio.run(go())
    assert len(swept) == 1
    assert swept[0][0] != loop_thread and swept[0][1] is not e.board.conn


# --- Who a turn answers (akhiq E2, W2) -------------------------------------------------------


@pytest.mark.parametrize(
    ("origin", "by_board", "want"),
    [
        ("message:lead", False, {"kind": "lead", "name": None}),
        ("message:web", False, {"kind": "member", "name": "web"}),
        ("message:uds:/tmp/cc-socks/1.sock", False, {"kind": "other", "name": None}),
        ("user", True, {"kind": "board", "name": None}),
        ("user", False, {"kind": "session", "name": None}),
    ],
)
def test_a_working_card_says_who_its_turn_answers(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, origin: str, by_board: bool, want: dict[str, object]
) -> None:
    e, _fake, csrf = env_with(locs, tmp_path, monkeypatch)
    if by_board:
        make_idle(e)
        assert compose(e, csrf, "add /prices").status_code == 202
    make_working(e, origin=origin)
    card = card_of(e)
    assert card["turn_from"] == want
    assert "/tmp" not in (card["origin"] or "")  # a sender's socket path never reaches it


def iso(t: datetime) -> str:
    return t.isoformat(timespec="milliseconds")


@pytest.mark.parametrize(
    ("later", "want"),
    [
        # A prompt typed in the session after a board message is the session's: with its turn's
        # Stop, or with that hook lost.
        ([("prompt_submitted", -0.05, "user"), ("turn_ended", 5.0, None),
          ("prompt_submitted", 30.0, "user"), ("tool_started", 31.0, None)], "session"),
        ([("prompt_submitted", -0.05, "user"),
          ("prompt_submitted", 30.0, "user"), ("tool_started", 31.0, None)], "session"),
        # A board user typing a cross-session wrapper (here one naming the lead's real socket)
        # never makes the turn the lead's.
        ([("prompt_submitted", 0.2, "message:lead"), ("tool_started", 1.0, None)], "board"),
    ],
)  # fmt: skip
def test_who_a_turn_after_a_board_message_answers(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, later: list[tuple[str, float, str | None]], want: str
) -> None:
    """A board message delivered a minute ago, then hooks ``(kind, seconds after it, origin)``."""
    e, _fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    assert compose(e, csrf, "add /prices").status_code == 202
    sent = datetime.now(UTC) - timedelta(seconds=60)
    e.board.conn.execute("UPDATE composer_entry SET sent_at = ?", (iso(sent),))
    e.board.conn.execute(  # it was idle when the message went
        "UPDATE observation SET received_at = ?", (iso(sent - timedelta(seconds=1)),)
    )
    for kind, after, origin in later:
        repo.add_observation(
            e.board.conn, launch_id=e.launch_id, source="hook:x", kind=kind, origin=origin,
            received_at=iso(sent + timedelta(seconds=after)),
        )  # fmt: skip
    assert card_of(e)["turn_from"] == {"kind": want, "name": None}


# --- Remote Control per conversation: its documented in-session command (D-27, research F-rc) --


@pytest.mark.parametrize(
    ("body", "typed"),
    [(None, "/remote-control api"), ({"name": " Reel review "}, "/remote-control Reel review")],
)
def test_remote_control_on_types_the_documented_command_once(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, body: dict[str, object] | None, typed: str
) -> None:
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    card = card_of(e)
    assert card["remote_control"] is None and card["remote_control_on_block_reason"] is None
    r = act(e, csrf, "remote-control", body)
    assert r.status_code == 202 and r.json() == {"outcome": "requested"}, r.text
    assert fake.events == [("paste", typed), ("enter", SESSION)]
    assert outcomes(e) == []  # nothing typed is kept


@pytest.mark.parametrize("path", ["remote-control", "remote-control/off"])
def test_a_command_is_never_sent_after_a_draft(locs, tmp_path, monkeypatch, path: str) -> None:  # type: ignore[no-untyped-def]
    """Something already typed in the input box would make the command part of a prompt: it is
    pasted after the draft and left there, never sent (review W4)."""
    fake = FakeTmux("\u276f fix the tests")
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, fake=fake)
    make_idle(e)
    if path.endswith("off"):
        hook_says(e, RC_ID, event="UserPromptSubmit", at=datetime(2099, 1, 1, 12, 0, tzinfo=UTC))
    assert refused(act(e, csrf, path)) == "not_submitted_draft"
    assert fake.kinds() == ["paste"]  # no Enter


def test_holds_only_reads_the_input_box_between_its_marker_and_edge() -> None:
    edge = "\u2500" * 20
    assert comp.holds_only(f"{edge}\n\u276f /remote-control api\n{edge}\n  ? for shortcuts\n",
                           "/remote-control api")  # fmt: skip
    # A hint after the command (not measured) is allowed; text before it never is.
    assert comp.holds_only(f"\u276f /remote-control [name]\n{edge}\n", "/remote-control")
    assert not comp.holds_only(f"\u276f fix the tests/remote-control api\n{edge}\n",
                               "/remote-control api")  # fmt: skip
    assert not comp.holds_only("no prompt here\n", "/remote-control api")


@pytest.mark.parametrize(("already_open", "keys"), [(False, ["paste", "enter"]), (True, [])])
def test_remote_control_confirmation_is_left_to_the_session(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, already_open: bool, keys: list[str]
) -> None:
    """Claude Code's one-time question is answered in the session, never from here; if it is
    already open, nothing is pasted into it (item 4)."""
    fake = FakeTmux(RC_CONFIRM if already_open else PROMPT)
    fake.on_enter = RC_CONFIRM
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, fake=fake)
    make_idle(e)
    r = act(e, csrf, "remote-control")
    assert r.status_code == 202 and r.json() == {"outcome": "confirm_in_session"}
    assert fake.kinds() == keys


@pytest.mark.parametrize(
    ("name", "code"),
    [("", "rc_name_empty"), ("a" * 81, "rc_name_too_long"), ("two\nlines", "rc_name_invalid")],
)
def test_remote_control_name_is_one_line_of_text(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, name: str, code: str
) -> None:
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    r = act(e, csrf, "remote-control", {"name": name})
    assert r.status_code == 400 and r.json()["error"]["code"] == code
    assert fake.events == []


# Claude Code's Remote Control status panel, as measured (002 research F-rc).
def rc_panel(cursor: str) -> str:
    rows = ["Disconnect this session",
            "Show QR code   Scan with your phone to open this session", "Continue"]  # fmt: skip
    opts = "\n".join(("  ❯ " if r.startswith(cursor) else "    ") + r for r in rows)
    return (f"─────\n  Remote Control\n\n  This session is available in the Claude mobile app"
            f" and at {LINK}.\n\n{opts}\n  Enter to select · Esc to continue\n")  # fmt: skip


class PanelTmux(FakeTmux):
    """A connected session: /remote-control opens the panel; Up moves its cursor; Enter on
    "Disconnect this session" disconnects; Escape closes it."""

    def __init__(self, *, panel: str | None = None, late: int = 0) -> None:
        super().__init__(PROMPT)
        self.cursor = 2
        self.panel = panel  # what /remote-control shows instead (an unexpected screen)
        self.late = late  # screen reads before the panel shows, after the command's Enter
        self.opening: str | None = None

    def capture(self, session: str, window: str = "claude", history: int = 200) -> str | None:
        if self.opening is not None:
            self.late -= 1
            if self.late < 0:
                self.screen, self.opening = self.opening, None
        return self.screen

    def press_enter(self, session: str, window: str = "claude") -> None:
        self.events.append(("enter", session))
        if self.screen.endswith("/remote-control"):
            panel = self.panel if self.panel is not None else rc_panel("Continue")
            if self.late:
                self.screen, self.opening = PROMPT, panel
            else:
                self.screen = panel
        elif "Remote Control\n" in self.screen and self.cursor == 0:
            self.screen = RC_OFF + PROMPT

    def press_up(self, session: str, window: str = "claude") -> None:
        self.events.append(("up", session))
        if self.panel is None:
            self.cursor = max(0, self.cursor - 1)
            self.screen = rc_panel(["Disconnect", "Show QR", "Continue"][self.cursor])

    def press_escape(self, session: str, window: str = "claude") -> None:
        self.events.append(("escape", session))
        self.screen = PROMPT


class SkippingPanel(PanelTmux):
    """An Up that lands somewhere other than the next choice up."""

    def press_up(self, session: str, window: str = "claude") -> None:
        self.events.append(("up", session))
        self.cursor = 0
        self.screen = rc_panel("Disconnect")


def panel_env(locs, tmp_path, monkeypatch, fake: PanelTmux):  # type: ignore[no-untyped-def]
    """A connected, idle session whose latest hook said Remote Control is on."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, fake=fake)
    set_state(e, "idle rc_on")
    return e, fake, csrf


@pytest.mark.parametrize(
    ("late", "already_open", "keys"),
    [
        (0, False, ["paste", "enter", "up", "up", "enter"]),
        (1, False, ["paste", "enter", "up", "up", "enter"]),  # it opens late: one more look
        # An earlier Turn off's panel opened late and is still there: nothing is typed into it;
        # it is verified and used (akhiq W6).
        (0, True, ["up", "up", "enter"]),
    ],
)
def test_remote_control_off_picks_disconnect_in_its_verified_panel(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, late: int, already_open: bool, keys: list[str]
) -> None:
    e, fake, csrf = panel_env(locs, tmp_path, monkeypatch, PanelTmux(late=late))
    if already_open:
        fake.screen = rc_panel("Continue")
    assert card_of(e)["remote_control_off_block_reason"] is None
    r = act(e, csrf, "remote-control/off")
    assert r.status_code == 202 and r.json() == {"outcome": "requested_off"}
    assert fake.kinds() == keys and all(s == SESSION for k, s in fake.events if k != "paste")


@pytest.mark.parametrize(
    ("panel", "escape"),
    [
        (rc_panel("Show QR"), True),  # the panel, but its cursor is not where it starts
        # Not the verified panel (a choice changed, or only its footer): no key at all (I1).
        (rc_panel("Continue").replace("Disconnect this session", "Disconnect"), False),
        ("  Some other picker\n  ❯ Yes\n  Enter to select · Esc to continue\n", False),
        (DIALOG_SCREEN, False),  # never Escape a dialog
        ("something else entirely\n", False),
        # No panel at all: it may have been disconnected since, and the typed command may have
        # turned it on again.
        ("❯ /remote-control\n" + PROMPT, False),
    ],
)
def test_remote_control_off_never_presses_a_key_on_an_unexpected_screen(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, panel: str, escape: bool
) -> None:
    """No other key, and the state is unknown until the next hook."""
    e, fake, csrf = panel_env(locs, tmp_path, monkeypatch, PanelTmux(panel=panel))
    assert refused(act(e, csrf, "remote-control/off")) == "rc_panel_unexpected"
    assert fake.kinds() == ["paste", "enter"] + (["escape"] if escape else [])  # no Up or Enter
    card = card_of(e)
    assert card["remote_control_state"] == "unknown" and card["remote_control"] is None


def test_turn_off_checks_the_cursor_right_before_every_key(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Each Up and the Enter go only after the screen, read together with the key, shows the
    cursor where it must be (review round 2, item 6)."""
    e, fake, csrf = panel_env(locs, tmp_path, monkeypatch, SkippingPanel())
    assert refused(act(e, csrf, "remote-control/off")) == "rc_panel_unexpected"
    assert fake.kinds() == ["paste", "enter", "up", "escape"]


def concurrently(e: Env, csrf: str, path: str, n: int = 2) -> list[httpx.Response]:
    """``n`` requests at once, as a double click sends them."""

    async def go() -> list[httpx.Response]:
        transport = httpx.ASGITransport(app=e.client.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", cookies=e.client.cookies
        ) as c:
            return list(await asyncio.gather(
                *(c.post(path, headers={"x-rubban-csrf": csrf}) for _ in range(n))
            ))  # fmt: skip

    return asyncio.run(go())


@pytest.mark.parametrize(
    ("verb", "state", "outcome"),
    [
        ("remote-control/off", "idle rc_on", "requested_off"),
        ("remote-control", "idle", "requested"),
    ],
)
def test_a_double_click_acts_once(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, verb: str, state: str, outcome: str
) -> None:
    """The second request is decided under the session's lock, after the first asked for its
    change, before any hook answered it: never typed again (turning it off and on again: akhiq
    E1)."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, fake=PanelTmux())
    set_state(e, state)
    rs = concurrently(e, csrf, f"/api/v1/cards/{e.launch_id}/{verb}")
    assert sorted(r.status_code for r in rs) == [202, 409]
    assert {r.json().get("outcome") or r.json()["error"]["code"] for r in rs} == {
        outcome, "rc_requested",
    }  # fmt: skip
    assert fake.kinds().count("paste") == 1


# --- Remote Control from Claude Code's hook signal (002 research F-rc, measured 2026-10-20) -----


def test_the_card_says_what_the_latest_hook_said(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Claude Code puts the connection's id in every hook's environment while Remote Control is
    on; the card follows the latest verified hook, with that hook and its time (Principle V)."""
    e, _fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    card = card_of(e)
    assert card["remote_control_state"] == "unknown"  # no hook since the service started
    assert card["remote_control"] is None and card["remote_control_source"] is None
    assert card["remote_control_on_block_reason"] is None  # it may be turned on while unknown
    assert card["remote_control_off_block_reason"] == "rc_unknown"
    said = datetime(2099, 1, 1, 12, 0, tzinfo=UTC)
    hook_says(e, RC_ID, event="UserPromptSubmit", at=said)
    card = card_of(e)
    assert card["remote_control_state"] == "on"
    assert card["remote_control"] == {"url": LINK, "kind": "session"}
    assert card["remote_control_source"] == "hook:UserPromptSubmit"
    assert card["remote_control_observed_at"] == said.isoformat()
    assert card["remote_control_off_block_reason"] is None
    assert card["remote_control_on_block_reason"] == "already_on"
    # Hours later, with no new hook, it is still what that hook said, with its age: no timer
    # turns it to unknown (the old screen rule), and no guess turns it off.
    hook_says(e, None, at=said + timedelta(seconds=5))  # disconnected since
    card = card_of(e)
    assert (card["remote_control_state"], card["remote_control"]) == ("off", None)
    assert card["remote_control_on_block_reason"] is None
    assert card["remote_control_off_block_reason"] == "not_on"


@pytest.mark.parametrize("version", [(2, 1, 303), None])
def test_silence_is_not_off_on_a_claude_code_not_measured_to_send_the_id(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, version: tuple[int, ...] | None
) -> None:
    """The id in hooks was measured on 2.1.304 (research F-rc): on an older or unknown Claude Code
    a hook without it says nothing, and the card stays unknown (Principles V, VII). An id that is
    there still says on."""
    e, _fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    monkeypatch.setattr(type(e.board), "claude_version", lambda _self: version)
    make_idle(e)
    said = datetime(2099, 1, 1, 12, 0, tzinfo=UTC)
    hook_says(e, None, at=said)
    assert card_of(e)["remote_control_state"] == "unknown"
    hook_says(e, RC_ID, event="UserPromptSubmit", at=said + timedelta(seconds=5))
    assert card_of(e)["remote_control_state"] == "on"


def test_a_board_request_is_requested_until_a_later_hook(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """After the board types the command, the card says so ("requested") and offers neither
    action until a hook received after it reports the connection."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    hook_says(e, None, at=datetime.now(UTC) - timedelta(seconds=30))
    r = act(e, csrf, "remote-control", {"name": "Reel review"})
    assert r.status_code == 202 and r.json() == {"outcome": "requested"}
    card = card_of(e)
    assert card["remote_control_requested"] == "on" and card["remote_control_state"] == "off"
    assert card["remote_control_on_block_reason"] == "rc_requested"
    assert card["remote_control_off_block_reason"] == "rc_requested"
    asked = datetime.fromisoformat(card["remote_control_requested_at"])  # when: its age is shown
    assert abs((datetime.now(UTC) - asked).total_seconds()) < 5
    earlier = "session_02EarlierConnection"  # a hook sent before the command, from another one
    hook_says(e, earlier, at=datetime.now(UTC) - timedelta(seconds=10))
    card = card_of(e)
    assert card["remote_control_requested"] == "on" and card["remote_control_name"] is None
    hook_says(e, RC_ID, at=datetime.now(UTC) + timedelta(seconds=1))
    card = card_of(e)
    assert card["remote_control_requested"] is None and card["remote_control_state"] == "on"
    assert card["remote_control_requested_at"] is None
    assert card["remote_control_name"] == "Reel review"  # the title typed with it
    assert fake.kinds() == ["paste", "enter"]


def test_turn_on_while_unknown_closes_the_panel_if_it_was_on(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Unknown, it may be turned on; if it was on after all, /remote-control opens Claude Code's
    status panel: that verified panel is closed with Escape, nothing else is pressed, and
    nothing is reported as requested."""
    fake = FakeTmux()
    fake.on_enter = rc_panel("Continue")
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, fake=fake)
    make_idle(e)
    assert refused(act(e, csrf, "remote-control")) == "already_on"
    assert fake.kinds() == ["paste", "enter", "escape"]
    assert card_of(e)["remote_control_requested"] is None


def test_a_stopped_session_has_no_remote_control_link(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, _fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    set_state(e, "offline rc_on")
    card = card_of(e)
    assert card["lane"] == "offline"
    assert card["remote_control"] is None and card["remote_control_state"] == "unknown"
