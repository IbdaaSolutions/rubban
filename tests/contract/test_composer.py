"""contracts/service-api.md compose + research E16 guards (FR-052, FR-065, FR-073)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from rubban import paths
from rubban.config import models as cfg
from rubban.service import composer as comp
from rubban.service import reconcile as rec_mod
from rubban.service.app import create_app
from rubban.service.reconcile import RcState, Reconciler, match_rc_event
from rubban.store import repo
from tests.contract.conftest import Env, make_env

ARABIC = "رتّب ملفات الإعداد\nثم أخبرني بما تغيّر 4"
PROMPT = "\u276f \n"  # Claude Code's input-box marker
# The top of a session's scrollback: Claude Code's welcome box (002 research F-rc, measured).
WELCOME = " \u2590\u259b\u2588\u2588\u2588\u259c\u258c   Claude Code v2.1.304\n"
DIALOG_MARK = "Do you want to proceed?"


class FakeTmux:
    """Records what would reach the session, in order. Like a real input box, a paste shows on
    screen (unless ``echo`` is off, to model a screen that does not show it)."""

    def __init__(
        self, screen: str = PROMPT, *, echo: bool = True, shows: str | None = None
    ) -> None:
        self.events: list[tuple[str, str]] = []
        self.screen = screen
        self.echo = echo
        self.shows = shows  # what the input box shows instead of the text (e.g. a placeholder)
        self.top = WELCOME  # what a read of the whole scrollback starts with

    def paste(self, session: str, text: str, window: str = "claude") -> None:
        self.events.append(("paste", text))
        if self.shows is not None:
            self.screen += self.shows
        elif self.echo:
            self.screen += text

    def press_enter(self, session: str, window: str = "claude") -> None:
        self.events.append(("enter", session))
        if DIALOG_MARK in self.screen:
            self.screen = PROMPT  # the dialog closes once answered

    def press_escape(self, session: str, window: str = "claude") -> None:
        self.events.append(("escape", session))
        if DIALOG_MARK in self.screen:
            self.screen = PROMPT

    def press_up(self, session: str, window: str = "claude") -> None:
        self.events.append(("up", session))

    def capture(self, session: str, window: str = "claude", history: int = 200) -> str | None:
        if history >= rec_mod.RC_FULL_HISTORY:
            return self.top + self.screen  # the whole scrollback: from the welcome box down
        return self.screen

    def history_complete(self, session: str, window: str = "claude") -> bool | None:
        return True  # the pane still holds its first line


def look(e: Env) -> None:
    """The reconciler reads the session's pane, as the service does every few seconds."""
    rec = e.board.reconciler
    launch = repo.get_launch(e.board.conn, e.launch_id)
    assert rec is not None and launch is not None
    asyncio.run(rec.rescan(launch))


def env_with(
    locs: paths.Locations,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    enabled: bool = True,
    screen: str = PROMPT,
    echo: bool = True,
    shows: str | None = None,
) -> tuple[Env, FakeTmux, str]:
    e = make_env(locs, tmp_path, cfg.Service.model_validate({"composer": {"enabled": enabled}}))
    e.client = TestClient(create_app(e.board), base_url="http://testserver")
    fake = FakeTmux(screen, echo=echo, shows=shows)
    for name in ("paste", "press_enter", "press_escape", "press_up", "capture", "history_complete"):
        monkeypatch.setattr(comp.tmux, name, getattr(fake, name))
    monkeypatch.setattr(comp, "SETTLE_SECONDS", 0)
    e.board.reconciler = Reconciler(e.board.conn, "demo")
    look(e)  # what its pane says about Remote Control: off (started without it, nothing since)
    csrf = e.login()
    return e, fake, csrf


def make_idle(e: Env) -> None:
    repo.add_observation(
        e.board.conn, launch_id=e.launch_id, source="hook:x", kind="session_started"
    )


def compose(e: Env, csrf: str, text: str = ARABIC):
    return e.client.post(f"/api/v1/cards/{e.launch_id}/compose", json={"text": text},
                         headers={"x-rubban-csrf": csrf})  # fmt: skip


def outcomes(e: Env) -> list[tuple[str, str]]:
    rows = e.board.conn.execute("SELECT user_id, outcome FROM composer_entry ORDER BY sent_at")
    return [(r["user_id"], r["outcome"]) for r in rows]


def test_delivers_exact_text_as_one_paste_then_one_enter(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    r = compose(e, csrf)
    assert r.status_code == 202, r.text
    assert fake.events == [("paste", ARABIC), ("enter", "rub_demo_api")]  # byte-for-byte, once
    assert outcomes(e) == [(e.owner.id, "delivered")]


@pytest.mark.parametrize(
    ("kind", "code"),
    [
        ("permission_requested", "waiting_on_me"),
        ("pane_dead", "offline"),
        ("tool_started", "working"),
    ],
)
def test_refuses_unless_idle_and_sends_nothing(
    locs, tmp_path, monkeypatch, kind: str, code: str
) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    if kind != "pane_dead":
        repo.add_observation(
            e.board.conn, launch_id=e.launch_id, source="hook:x", kind="prompt_submitted"
        )
    repo.add_observation(
        e.board.conn,
        launch_id=e.launch_id,
        source="tmux" if kind == "pane_dead" else "hook:x",
        kind=kind,
    )
    r = compose(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == code
    assert fake.events == []


def test_dialog_on_screen_means_no_enter(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    dialog = " Do you want to proceed?\n \u276f 1. Yes\n Esc to cancel\n"
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, screen=dialog)
    make_idle(e)
    r = compose(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_submitted_dialog"
    assert ("enter", "rub_demo_api") not in fake.events  # E16: Enter would approve the dialog
    assert outcomes(e)[-1][1] == "failed"


def test_disabled_by_default(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, enabled=False)
    make_idle(e)
    r = compose(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "composer_disabled"
    assert fake.events == []
    card = e.client.get("/api/v1/cards").json()["cards"][0]
    assert (
        card["composer_available"] is False and card["composer_block_reason"] == "composer_disabled"
    )
    assert cfg.Service().composer.enabled is False


def test_concurrent_composes_never_interleave(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    c = comp.Composer(e.board.conn, enabled=True)
    launch = repo.get_launch(e.board.conn, e.launch_id)
    assert launch is not None

    async def go() -> None:
        await asyncio.gather(*(c.deliver(e.owner.id, launch, f"text-{i}") for i in range(5)))

    asyncio.run(go())
    kinds = [k for k, _ in fake.events]
    assert kinds == ["paste", "enter"] * 5  # each paste is followed by its own Enter


@pytest.mark.parametrize("bad", [{"text": ""}, {"text": "   "}, {"text": "x" * 8001}, {}])
def test_rejects_empty_or_oversized_text(locs, tmp_path, monkeypatch, bad: dict[str, str]) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    r = e.client.post(
        f"/api/v1/cards/{e.launch_id}/compose", json=bad, headers={"x-rubban-csrf": csrf}
    )
    assert r.status_code == 400
    assert fake.events == []


def test_unknown_state_refuses(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)  # no signal yet: the lane is Unknown
    r = compose(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "unknown"
    assert fake.events == []


@pytest.mark.parametrize(
    "tricky",
    ["first\x1b[201~ then keys", "ctrl-c \x03", "carriage\rreturn", "bell\x07", "c1 \x9b"],
)
def test_control_characters_are_refused_before_anything_is_sent(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, tricky
) -> None:
    """An Escape could end the bracketed paste early and turn the rest into keystrokes (and a
    raw Ctrl-C or CR would act on an app without bracketed paste), so such text never leaves."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    r = compose(e, csrf, tricky)
    assert r.status_code == 400 and r.json()["error"]["code"] == "control_characters"
    assert fake.events == []


def test_tabs_and_newlines_are_fine(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    assert compose(e, csrf, "a\tb\nc").status_code == 202
    assert fake.events[0] == ("paste", "a\tb\nc")


@pytest.mark.parametrize("screen", ["", "something unrecognised\n"])
def test_no_enter_without_seeing_the_paste(locs, tmp_path, monkeypatch, screen) -> None:  # type: ignore[no-untyped-def]
    """Positive evidence (research R7): an empty or unrecognised screen never gets the Enter."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, screen=screen, echo=False)
    make_idle(e)
    r = compose(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_submitted_dialog"
    assert ("enter", "rub_demo_api") not in fake.events


def test_long_paste_placeholder_counts_as_seen(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, shows="[Pasted text #1 +40 lines]")
    make_idle(e)
    assert compose(e, csrf, "line\n" * 40).status_code == 202
    assert fake.events[-1] == ("enter", "rub_demo_api")


@pytest.mark.parametrize(
    "screen",
    [
        "Earlier: [Pasted text #1 +40 lines]\nUnrecognised UI\n",  # placeholder already there
        f"{ARABIC}\nan earlier copy of the same text\n",  # the text was already on screen
    ],
)
def test_evidence_must_be_new_and_in_the_input_box(locs, tmp_path, monkeypatch, screen) -> None:  # type: ignore[no-untyped-def]
    """Old screen content never counts as proof that this paste landed (research R7, E16)."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, screen=screen, echo=False)
    make_idle(e)
    r = compose(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_submitted_dialog"
    assert ("enter", "rub_demo_api") not in fake.events


def test_text_far_above_the_input_box_is_not_evidence(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Only the bottom of the visible screen is the input box: the paste landing elsewhere
    (e.g. printed high above by something else) is not proof."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, echo=False)
    fake.screen = PROMPT
    original = fake.paste

    def paste_above(session: str, text: str, window: str = "claude") -> None:
        original(session, text, window)
        fake.screen = text + "\n" + "\n".join(f"line {i}" for i in range(20)) + "\n" + PROMPT

    monkeypatch.setattr(comp.tmux, "paste", paste_above)
    make_idle(e)
    r = compose(e, csrf)
    assert r.status_code == 409 and ("enter", "rub_demo_api") not in fake.events


def test_the_record_keeps_no_text(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, _fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    compose(e, csrf)
    row = e.board.conn.execute("SELECT text, chars FROM composer_entry").fetchone()
    assert row["text"] == "" and row["chars"] == len(ARABIC)


def test_new_output_above_the_prompt_is_not_the_paste(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The text appearing as OUTPUT (not in the input box after the prompt) is no evidence."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, screen="status\n\u276f \n", echo=False)
    original = fake.paste

    def paste_as_output(session: str, text: str, window: str = "claude") -> None:
        original(session, text, window)
        fake.screen = f"status\nresult: {text}\n\u276f \n"

    monkeypatch.setattr(comp.tmux, "paste", paste_as_output)
    make_idle(e)
    r = compose(e, csrf, "hello world")
    assert r.status_code == 409 and ("enter", "rub_demo_api") not in fake.events


# --- Interrupt: one Escape for a working session, never while it asks (research E27) --------


def make_working(e: Env, *, origin: str = "user") -> None:
    make_idle(e)
    repo.add_observation(e.board.conn, launch_id=e.launch_id, source="hook:x",
                         kind="prompt_submitted", origin=origin)  # fmt: skip
    repo.add_observation(e.board.conn, launch_id=e.launch_id, source="hook:x", kind="tool_started")


def interrupt(e: Env, csrf: str | None):
    headers = {"x-rubban-csrf": csrf} if csrf else {}
    return e.client.post(f"/api/v1/cards/{e.launch_id}/interrupt", headers=headers)


WORKING_SCREEN = "✻ Working… (esc to interrupt)\n" + PROMPT
# What the session shows once Escape stopped its turn (research E27, measured).
INTERRUPTED_SCREEN = "  ⎿  Interrupted · What should Claude do instead?\n\n" + PROMPT


def stops_on_escape(fake: FakeTmux, monkeypatch: pytest.MonkeyPatch) -> None:
    escape = fake.press_escape

    def stopped(session: str, window: str = "claude") -> None:
        escape(session, window)
        fake.screen = INTERRUPTED_SCREEN

    monkeypatch.setattr(comp.tmux, "press_escape", stopped)


def test_interrupt_sends_one_escape_to_a_working_session(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, screen=WORKING_SCREEN)
    stops_on_escape(fake, monkeypatch)
    make_working(e)
    card = e.client.get("/api/v1/cards").json()["cards"][0]
    assert card["interrupt_block_reason"] is None
    r = interrupt(e, csrf)
    assert r.status_code == 202 and r.json() == {"outcome": "interrupted"}
    assert fake.events == [("escape", "rub_demo_api")]


def test_interrupt_is_uncertain_unless_the_screen_shows_the_turn_stopped(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch
) -> None:
    """The Escape went, but the session still shows its work: never reported as stopped."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, screen=WORKING_SCREEN)
    make_working(e)
    r = interrupt(e, csrf)
    assert r.status_code == 202 and r.json() == {"outcome": "uncertain"}
    assert fake.events == [("escape", "rub_demo_api")]


def test_interrupt_never_sends_two_escapes_in_a_row(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Escape twice opens Claude Code's rewind picker: a second click waits out the cooldown."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, screen=WORKING_SCREEN)
    clock = [100.0]
    e.board.composer = comp.Composer(e.board.conn, enabled=True, clock=lambda: clock[0])
    make_working(e)
    assert interrupt(e, csrf).status_code == 202
    r = interrupt(e, csrf)  # still Working: no hook has said otherwise yet
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_interrupting"
    assert fake.events == [("escape", "rub_demo_api")]
    clock[0] += comp.INTERRUPT_COOLDOWN_SECONDS
    assert interrupt(e, csrf).status_code == 202
    assert fake.events == [("escape", "rub_demo_api")] * 2


def test_interrupt_runs_tmux_off_the_event_loop(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Interrupt and Remote Control drive tmux from a worker thread: a slow tmux never holds up
    the board or the hooks (akhiq review W7)."""
    import threading

    e, fake, _csrf = env_with(locs, tmp_path, monkeypatch, screen=WORKING_SCREEN)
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


@pytest.mark.parametrize(
    ("state", "code"),
    [("waiting", "waiting_on_me"), ("idle", "not_working"), ("off", "composer_disabled")],
)
def test_interrupt_refused_unless_working_and_sends_nothing(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, state: str, code: str
) -> None:
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, enabled=state != "off")
    if state == "idle":
        make_idle(e)
    else:
        make_working(e)
    if state == "waiting":  # Escape would deny the pending request (E27)
        repo.add_observation(e.board.conn, launch_id=e.launch_id, source="hook:x",
                             kind="permission_requested")  # fmt: skip
    card = e.client.get("/api/v1/cards").json()["cards"][0]
    assert card["interrupt_block_reason"] == code
    r = interrupt(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == code
    assert fake.events == []


def test_interrupt_never_presses_escape_over_a_dialog(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """No hook has said so yet, but the screen shows a question: Escape would answer it."""
    dialog = " Do you want to proceed?\n ❯ 1. Yes\n Esc to cancel\n"
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, screen=dialog)
    make_working(e)
    r = interrupt(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "dialog_showing"
    assert fake.events == []


def test_interrupt_needs_a_signed_in_writer(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    make_working(e)
    assert interrupt(e, None).status_code == 403  # no CSRF token: refused
    anonymous = TestClient(create_app(e.board), base_url="http://testserver")
    assert anonymous.post(f"/api/v1/cards/{e.launch_id}/interrupt").status_code == 401
    assert fake.events == []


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
    card = e.client.get("/api/v1/cards").json()["cards"][0]
    assert card["turn_from"] == want
    assert "/tmp" not in (card["origin"] or "")  # a sender's socket path never reaches the board


# --- Remote Control per conversation: its documented in-session command (D-27, research F-rc) --

LINK = "https://claude.ai/code/session_01AbCdEfGhIjKlMnOpQrStUv"
# What Claude Code prints, measured 2026-10-20 (002 research F-rc).
RC_BANNER = f"  /remote-control is active · Continue here, on your phone, or at {LINK}\n"
RC_ON = f"❯ /remote-control api\n{RC_BANNER}"
RC_OFF = "❯ /remote-control\n  ⎿  Remote Control disconnected.\n"
RC_CONFIRM = " Enable Remote Control?\n ❯ 1. Enable Remote Control\n   2. Never mind\n"


def remote_control(e: Env, csrf: str | None):
    headers = {"x-rubban-csrf": csrf} if csrf else {}
    return e.client.post(f"/api/v1/cards/{e.launch_id}/remote-control", headers=headers)


def card_of(e: Env) -> dict[str, object]:
    return e.client.get("/api/v1/cards").json()["cards"][0]


def test_remote_control_on_types_the_documented_command_once(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    card = card_of(e)
    assert card["remote_control"] is None and card["remote_control_on_block_reason"] is None
    r = remote_control(e, csrf)
    assert r.status_code == 202 and r.json() == {"outcome": "requested"}
    assert fake.events == [("paste", "/remote-control api"), ("enter", "rub_demo_api")]
    assert outcomes(e) == []  # nothing typed is kept


def test_remote_control_confirmation_is_left_to_the_session(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    enter = fake.press_enter

    def asks(session: str, window: str = "claude") -> None:
        enter(session, window)
        fake.screen = RC_CONFIRM  # Claude Code's one-time question

    monkeypatch.setattr(comp.tmux, "press_enter", asks)
    r = remote_control(e, csrf)
    assert r.status_code == 202 and r.json() == {"outcome": "confirm_in_session"}
    assert [k for k, _ in fake.events] == ["paste", "enter"]  # never answered from here


@pytest.mark.parametrize(
    ("state", "code"),
    [
        ("waiting", "waiting_on_me"),
        ("working", "working"),
        ("off", "composer_disabled"),
        ("on", "already_on"),
    ],
)
def test_remote_control_on_refused_and_sends_nothing(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, state: str, code: str
) -> None:
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, enabled=state != "off")
    if state == "working":
        make_working(e)
    else:
        make_idle(e)
    if state == "waiting":
        repo.add_observation(e.board.conn, launch_id=e.launch_id, source="hook:x",
                             kind="permission_requested")  # fmt: skip
    if state == "on":  # run again, the command would open Claude Code's status panel
        e.board.reconciler = Reconciler(e.board.conn, "demo")
        e.board.reconciler.rc[e.launch_id] = RcState("on", LINK, observed_at=datetime.now(UTC))
    assert card_of(e)["remote_control_on_block_reason"] == code
    r = remote_control(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == code
    assert fake.events == []


def test_remote_control_on_never_over_a_dialog(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    dialog = " Do you want to proceed?\n ❯ 1. Yes\n Esc to cancel\n"
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, screen=dialog)
    make_idle(e)
    r = remote_control(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "dialog_showing"
    assert fake.events == []


def test_remote_control_on_needs_a_signed_in_writer(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    assert remote_control(e, None).status_code == 403
    anonymous = TestClient(create_app(e.board), base_url="http://testserver")
    assert anonymous.post(f"/api/v1/cards/{e.launch_id}/remote-control").status_code == 401
    assert fake.events == []


def test_rc_state_follows_the_latest_line_claude_code_printed() -> None:
    assert match_rc_event("❯ hello\n") is None  # nothing said: unknown, never "off"
    assert match_rc_event("  ? for shortcuts       /rc active\n") is None  # the footer never counts
    assert match_rc_event(RC_ON) == RcState("on", LINK, "api")
    assert match_rc_event(RC_ON + "⏺ work\n" + RC_OFF) == RcState("off")
    again = RC_ON.replace("01AbCd", "02ZyXw").replace("api", "Reel review")
    assert match_rc_event(RC_ON + RC_OFF + again) == RcState(
        "on", LINK.replace("01AbCd", "02ZyXw"), "Reel review"
    )
    # A startup banner has no command above it: only at the top of the whole scrollback.
    assert match_rc_event(RC_BANNER) is None
    assert match_rc_event(RC_BANNER, startup=True) == RcState("on", LINK, None)
    assert match_rc_event("❯ hi\n" * 40 + RC_BANNER, startup=True) is None  # not at its top
    # Nor once the conversation has begun: a reply quoting the banner near the top of a session
    # (its continuation lines sit at the same two-space indent) is conversation text.
    quoted = "❯ how does it look?\n⏺ Like this:\n" + RC_BANNER
    assert match_rc_event(quoted, startup=True) is None


@pytest.mark.parametrize(
    "text",
    [
        # A reply quoting the banner: indented like it, but no command of its own above it.
        f"❯ what does it print?\n⏺ It prints:\n{RC_BANNER}",
        # A command's output that happens to read like the disconnect line.
        "❯ run it\n⏺ Bash(cat notes.txt)\n  ⎿  Remote Control disconnected.\n",
        # The banner's words without its link.
        "❯ /remote-control api\n  /remote-control is active\n",
        # A tool's output (5-space continuation under "  ⎿  ") echoing a command and its banner.
        f"❯ run it\n⏺ Bash(cat notes.txt)\n  ⎿  notes\n     ❯ /remote-control evil\n"
        f"     {RC_BANNER}",
        # The same shape forging a disconnect under the real banner's command.
        "❯ run it\n⏺ Bash(cat notes.txt)\n  ⎿  notes\n     ❯ /remote-control\n"
        "       ⎿  Remote Control disconnected.\n",
        # A reply (2-space continuation under "⏺ ") quoting the command's echo and its banner.
        f"❯ how?\n⏺ Like this:\n  ❯ /remote-control evil\n{RC_BANNER}",
    ],
)
def test_conversation_text_is_never_a_remote_control_line(text: str) -> None:
    """Only Claude Code's own lines, where it prints them, count (akhiq review E3)."""
    assert match_rc_event(text) is None
    assert match_rc_event(RC_ON + text) == RcState("on", LINK, "api")  # the real one still holds


class PaneTmux(FakeTmux):
    """A pane whose scrollback says what Claude Code printed, with tmux's own history state."""

    def __init__(self, screen: str = PROMPT, *, whole: bool = True) -> None:
        super().__init__(screen)
        self.whole = whole

    def history_complete(self, session: str, window: str = "claude") -> bool | None:
        return self.whole


@pytest.mark.parametrize(
    ("screen", "whole", "started_with_rc", "want"),
    [
        (PROMPT + RC_ON, True, False, "on"),  # turned on in the session (board or by hand)
        (RC_ON + RC_OFF + PROMPT, True, True, "off"),  # disconnected since its start
        (PROMPT, True, False, "off"),  # its whole scrollback: nothing since its start
        (PROMPT, True, True, "unknown"),  # started with it, no banner: connecting, or declined
        (RC_BANNER + PROMPT, True, True, "on"),  # its startup banner, at the top
        (RC_BANNER + PROMPT, False, True, "unknown"),  # its top may have scrolled away
        (PROMPT, False, False, "unknown"),  # its start has scrolled away: never a guess
        (PROMPT, False, True, "unknown"),
    ],
)
def test_the_card_says_what_the_pane_says(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, screen: str, whole: bool, started_with_rc: bool, want: str
) -> None:
    e, _fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    pane = PaneTmux(screen, whole=whole)
    monkeypatch.setattr(rec_mod.tmux, "capture", pane.capture)
    monkeypatch.setattr(rec_mod.tmux, "history_complete", pane.history_complete)
    make_idle(e)
    if started_with_rc:
        argv = '["claude", "--name=api", "--remote-control=api"]'
        e.board.conn.execute("UPDATE launch_record SET argv = ? WHERE id = ?", (argv, e.launch_id))
    rec = Reconciler(e.board.conn, "demo")
    e.board.reconciler = rec
    launch = repo.get_launch(e.board.conn, e.launch_id)
    assert launch is not None
    assert card_of(e)["remote_control_state"] == "unknown"  # before anything looked: never a guess
    rec._pane_text(launch)  # pyright: ignore[reportPrivateUsage]
    card = card_of(e)
    assert card["remote_control_state"] == want
    assert (card["remote_control"] is not None) == (want == "on")
    if want == "unknown":
        assert card["remote_control_on_block_reason"] == "rc_unknown"
        assert card["remote_control_off_block_reason"] == "rc_unknown"
    if screen.endswith(RC_ON):
        assert card["remote_control"] == {"url": LINK, "kind": "session"}
        assert card["remote_control_name"] == "api"
        assert card["remote_control_off_block_reason"] is None
        pane.screen += RC_OFF  # disconnected later: the next look follows it
        rec._pane_text(launch)  # pyright: ignore[reportPrivateUsage]
        assert card_of(e)["remote_control_state"] == "off"


def _launch(e: Env, *, started_with_rc: bool) -> repo.Launch:
    if started_with_rc:
        argv = '["claude", "--name=api", "--remote-control=api"]'
        e.board.conn.execute("UPDATE launch_record SET argv = ? WHERE id = ?", (argv, e.launch_id))
    launch = repo.get_launch(e.board.conn, e.launch_id)
    assert launch is not None
    return launch


@pytest.mark.parametrize(
    ("top", "screen", "started_with_rc", "want"),
    [
        (WELCOME, PROMPT, False, "off"),  # its first line is there: nothing since its start
        # /clear wiped the scrollback (CSI 3J): tmux has dropped nothing, yet what was printed
        # before it is gone. Without the welcome box at the top, silence is no proof of "off".
        ("", PROMPT, False, "unknown"),
        ("", PROMPT, True, "unknown"),
        ("", RC_BANNER + PROMPT, True, "unknown"),  # nor a top banner its startup banner
        (WELCOME, RC_BANNER + PROMPT, True, "on"),
        # Measured (2.1.304, round 4): /clear wipes the scrollback, prints the welcome box again
        # and echoes the command at column 0. Anything said before it, a banner included, is gone.
        (WELCOME, "\u276f /clear\n" + PROMPT, False, "unknown"),
    ],
)
def test_off_from_silence_needs_the_sessions_first_line(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, top: str, screen: str, started_with_rc: bool, want: str
) -> None:
    """akhiq review round 3, W1: "the whole scrollback" means tmux dropped nothing AND it still
    starts with Claude Code's welcome box."""
    e, _fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    pane = PaneTmux(screen, whole=True)
    pane.top = top
    monkeypatch.setattr(rec_mod.tmux, "capture", pane.capture)
    monkeypatch.setattr(rec_mod.tmux, "history_complete", pane.history_complete)
    launch = _launch(e, started_with_rc=started_with_rc)
    assert rec_mod.read_remote_control(launch).state == want


def test_a_failed_rescan_is_unknown_not_the_last_reading(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """akhiq review round 3, INFO 6: a board action that cannot read the pane acts on "unknown",
    never on a reading of any age."""
    e, _fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    rec = Reconciler(e.board.conn, "demo")
    launch = _launch(e, started_with_rc=False)
    rec.rc[launch.id] = RcState("on", LINK, "api", observed_at=datetime.now(UTC))
    monkeypatch.setattr(rec_mod.tmux, "capture", lambda s, w="claude", history=200: None)
    assert asyncio.run(rec.rescan(launch)).state == "unknown"


class _ThreadConn:
    """The service's connection, noting the thread of every statement."""

    def __init__(self, conn, threads: list[int]) -> None:  # type: ignore[no-untyped-def]
        self._conn, self._threads = conn, threads

    def execute(self, *a, **k):  # type: ignore[no-untyped-def]
        import threading

        self._threads.append(threading.get_ident())
        return self._conn.execute(*a, **k)

    def __getattr__(self, name: str):  # type: ignore[no-untyped-def]
        return getattr(self._conn, name)


def _alive(session: str) -> list[rec_mod.tmux.Window]:
    return [rec_mod.tmux.Window("claude", 0, 1, False, None)]


def test_a_tick_reads_tmux_off_the_event_loop(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """akhiq review round 3, W2: a slow tmux never holds up the board or the hooks; the database
    stays on the event loop's thread."""
    import threading

    e, _fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    tmux_threads: list[int] = []
    db_threads: list[int] = []

    def noted(fn):  # type: ignore[no-untyped-def]
        def call(*a, **k):  # type: ignore[no-untyped-def]
            tmux_threads.append(threading.get_ident())
            return fn(*a, **k)

        return call

    monkeypatch.setattr(rec_mod.tmux, "windows", noted(_alive))
    monkeypatch.setattr(rec_mod.tmux, "capture", noted(lambda s, w="claude", history=200: PROMPT))
    monkeypatch.setattr(rec_mod.tmux, "history_complete", noted(lambda s, w="claude": True))
    rec = Reconciler(_ThreadConn(e.board.conn, db_threads), "demo")  # type: ignore[arg-type]

    async def go() -> int:
        await rec.tick_async()
        return threading.get_ident()

    loop_thread = asyncio.run(go())
    assert tmux_threads and loop_thread not in tmux_threads
    assert db_threads and set(db_threads) == {loop_thread}
    launch = repo.get_launch(e.board.conn, e.launch_id)
    assert launch is not None
    assert rec.remote_control(launch).state == "unknown"  # no welcome box in this pane: unknown


def test_first_full_reads_are_spread_across_ticks(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """akhiq review round 3, W2: at service start every running session needs its first full read;
    at most RC_FULL_READS_PER_TICK happen in one tick, and every session gets one."""
    e, _fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    for i in range(5):
        repo.record_launch(
            e.board.conn, workspace="demo", member=f"m{i}", kind="member_session",
            tmux_session=f"rub_demo_m{i}", tmux_window="claude", argv=["claude"],
            settings_path=None, cwd=str(tmp_path),
        )  # fmt: skip
    full: list[str] = []

    def capture(session: str, window: str = "claude", history: int = 200) -> str | None:
        if history >= rec_mod.RC_FULL_HISTORY:
            full.append(session)
            return WELCOME + PROMPT
        return PROMPT

    monkeypatch.setattr(rec_mod.tmux, "windows", _alive)
    monkeypatch.setattr(rec_mod.tmux, "capture", capture)
    monkeypatch.setattr(rec_mod.tmux, "history_complete", lambda s, w="claude": True)
    rec = Reconciler(e.board.conn, "demo")
    per_tick: list[int] = []
    for _ in range(6):
        before = len(full)
        asyncio.run(rec.tick_async())
        per_tick.append(len(full) - before)
    assert max(per_tick) <= rec_mod.RC_FULL_READS_PER_TICK
    assert sorted(full) == sorted({*full}) and len(full) == 6  # each session once, all of them
    assert {r.state for r in rec.rc.values()} == {"off"}


def test_remote_control_on_with_a_chosen_name(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    r = e.client.post(f"/api/v1/cards/{e.launch_id}/remote-control",
                      json={"name": " Reel review "}, headers={"x-rubban-csrf": csrf})  # fmt: skip
    assert r.status_code == 202, r.text
    assert fake.events == [("paste", "/remote-control Reel review"), ("enter", "rub_demo_api")]


@pytest.mark.parametrize(
    ("name", "code"),
    [("", "rc_name_empty"), ("a" * 81, "rc_name_too_long"), ("two\nlines", "rc_name_invalid"),
     ("tab\there", "rc_name_invalid"), ("esc\x1b[2J", "rc_name_invalid")],
)  # fmt: skip
def test_remote_control_name_is_one_line_of_text(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, name: str, code: str
) -> None:
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    r = e.client.post(f"/api/v1/cards/{e.launch_id}/remote-control",
                      json={"name": name}, headers={"x-rubban-csrf": csrf})  # fmt: skip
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

    def __init__(
        self, *, panel: str | None = None, history: str = "", late: int = 0, prints: bool = True
    ) -> None:
        super().__init__(history + PROMPT)
        self.history = history  # what the conversation already shows above the prompt
        self.cursor = 2
        self.panel = panel  # what /remote-control shows instead (an unexpected screen)
        self.late = late  # screen reads before the panel shows, after the command's Enter
        self.opening: str | None = None
        self.prints = prints  # whether disconnecting prints its line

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
                self.screen, self.opening = self.history + PROMPT, panel
            else:
                self.screen = panel
        elif "Remote Control\n" in self.screen and self.cursor == 0:
            self.screen = self.history + (RC_OFF if self.prints else "") + PROMPT

    def press_up(self, session: str, window: str = "claude") -> None:
        self.events.append(("up", session))
        if self.panel is None:
            self.cursor = max(0, self.cursor - 1)
            self.screen = rc_panel(["Disconnect", "Show QR", "Continue"][self.cursor])

    def press_escape(self, session: str, window: str = "claude") -> None:
        self.events.append(("escape", session))
        self.screen = PROMPT


def panel_env(locs, tmp_path, monkeypatch, panel: str | None = None, cls=PanelTmux, **kw):  # type: ignore[no-untyped-def]
    e, _fake, csrf = env_with(locs, tmp_path, monkeypatch)
    fake = cls(panel=panel, **kw)
    for name in ("paste", "press_enter", "press_escape", "press_up", "capture"):
        monkeypatch.setattr(comp.tmux, name, getattr(fake, name))
    make_idle(e)
    e.board.reconciler = Reconciler(e.board.conn, "demo")
    e.board.reconciler.rc[e.launch_id] = RcState("on", LINK, "api", observed_at=datetime.now(UTC))
    return e, fake, csrf


def turn_off(e: Env, csrf: str | None):
    headers = {"x-rubban-csrf": csrf} if csrf else {}
    return e.client.post(f"/api/v1/cards/{e.launch_id}/remote-control/off", headers=headers)


def test_remote_control_off_picks_disconnect_in_its_verified_panel(
    locs, tmp_path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = panel_env(locs, tmp_path, monkeypatch)
    assert card_of(e)["remote_control_off_block_reason"] is None
    r = turn_off(e, csrf)
    assert r.status_code == 202 and r.json() == {"outcome": "disconnected"}
    assert fake.events == [("paste", "/remote-control"), ("enter", "rub_demo_api"),
                           ("up", "rub_demo_api"), ("up", "rub_demo_api"),
                           ("enter", "rub_demo_api")]  # fmt: skip


@pytest.mark.parametrize(
    ("panel", "escape"),
    [
        (rc_panel("Show QR"), True),  # the panel, but its cursor is not where it starts
        # Not the verified panel (a choice changed, or only its footer): no key at all (I1).
        (rc_panel("Continue").replace("Disconnect this session", "Disconnect"), False),
        ("  Some other picker\n  ❯ Yes\n  Enter to select · Esc to continue\n", False),
        (" Do you want to proceed?\n ❯ 1. Yes\n Esc to cancel\n", False),  # never Escape a dialog
        ("something else entirely\n", False),
    ],
)
def test_remote_control_off_never_presses_a_key_on_an_unexpected_screen(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, panel: str, escape: bool
) -> None:
    e, fake, csrf = panel_env(locs, tmp_path, monkeypatch, panel=panel)
    r = turn_off(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "rc_panel_unexpected"
    after_command = fake.events[2:]
    assert after_command == ([("escape", "rub_demo_api")] if escape else [])  # never Up or Enter


@pytest.mark.parametrize(("state", "code"), [("off", "not_on"), ("unknown", "rc_unknown"),
                                             ("waiting", "waiting_on_me")])  # fmt: skip
def test_remote_control_off_refused_and_sends_nothing(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, state: str, code: str
) -> None:
    e, fake, csrf = panel_env(locs, tmp_path, monkeypatch)
    rec = e.board.reconciler
    assert rec is not None
    if state == "waiting":
        repo.add_observation(e.board.conn, launch_id=e.launch_id, source="hook:x",
                             kind="permission_requested")  # fmt: skip
    else:
        rec.rc[e.launch_id] = RcState(state, observed_at=datetime.now(UTC))
    assert card_of(e)["remote_control_off_block_reason"] == code
    r = turn_off(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == code
    assert fake.events == []
    assert turn_off(e, None).status_code == 403  # a signed-in writer only


def test_turn_off_reports_disconnected_only_for_a_new_line(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """An earlier "disconnected" line still on screen is not this one's result (akhiq W1)."""
    e, fake, csrf = panel_env(locs, tmp_path, monkeypatch, history=RC_OFF + RC_ON, prints=False)
    r = turn_off(e, csrf)
    assert r.status_code == 202 and r.json() == {"outcome": "uncertain"}
    assert [k for k, _ in fake.events] == ["paste", "enter", "up", "up", "enter"]


def test_turn_off_disconnects_after_an_earlier_disconnect(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, _fake, csrf = panel_env(locs, tmp_path, monkeypatch, history=RC_OFF + RC_ON)
    r = turn_off(e, csrf)
    assert r.status_code == 202 and r.json() == {"outcome": "disconnected"}


def test_turn_off_continues_in_a_panel_already_open(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """An earlier Turn off's panel opened late and is still there: nothing is typed into it; it
    is verified and used (akhiq W6)."""
    e, fake, csrf = panel_env(locs, tmp_path, monkeypatch)
    fake.screen = rc_panel("Continue")
    r = turn_off(e, csrf)
    assert r.status_code == 202 and r.json() == {"outcome": "disconnected"}
    assert [k for k, _ in fake.events] == ["up", "up", "enter"]


def test_turn_off_looks_again_for_a_panel_that_opens_late(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = panel_env(locs, tmp_path, monkeypatch, late=1)
    r = turn_off(e, csrf)
    assert r.status_code == 202 and r.json() == {"outcome": "disconnected"}
    assert [k for k, _ in fake.events] == ["paste", "enter", "up", "up", "enter"]


def test_turn_off_that_turned_it_on_says_so(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The board read "on", but the session was off: the typed /remote-control turned it on (a
    new "is active" line where its panel should be). Said as such, no other key, and the card
    follows what the pane says now (review round 2, item 1)."""
    link = LINK.replace("01AbCd", "03NeWw")
    banner = "❯ /remote-control\n" + RC_BANNER.replace(LINK, link) + PROMPT
    e, fake, csrf = panel_env(locs, tmp_path, monkeypatch, panel=banner)
    r = turn_off(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "rc_turned_on"
    assert [k for k, _ in fake.events] == ["paste", "enter"]
    card = card_of(e)
    assert card["remote_control_state"] == "on"
    assert card["remote_control"] == {"url": link, "kind": "session"}


class SkippingPanel(PanelTmux):
    """An Up that lands somewhere other than the next choice up."""

    def press_up(self, session: str, window: str = "claude") -> None:
        self.events.append(("up", session))
        self.cursor = 0
        self.screen = rc_panel("Disconnect")


def test_turn_off_checks_the_cursor_right_before_every_key(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Each Up and the Enter go only after the screen, read together with the key, shows the
    cursor where it must be (review round 2, item 6)."""
    e, fake, csrf = panel_env(locs, tmp_path, monkeypatch, cls=SkippingPanel)
    r = turn_off(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "rc_panel_unexpected"
    assert [k for k, _ in fake.events] == ["paste", "enter", "up", "escape"]


def test_remote_control_on_never_types_into_its_confirmation(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Claude Code's one-time question is already open: nothing is pasted into it (item 4)."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    fake.screen = RC_CONFIRM
    r = remote_control(e, csrf)
    assert r.status_code == 202 and r.json() == {"outcome": "confirm_in_session"}
    assert fake.events == []


def test_the_card_is_unknown_while_its_command_is_pending(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Typed moments ago, its result not on screen yet: the card offers no button the composer
    would refuse (item 2)."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    t = [1000.0]
    e.board.composer = comp.Composer(e.board.conn, True, clock=lambda: t[0])
    enter = fake.press_enter

    def typed(session: str, window: str = "claude") -> None:
        enter(session, window)
        fake.screen = "❯ /remote-control api\n" + PROMPT  # no banner yet

    monkeypatch.setattr(comp.tmux, "press_enter", typed)
    assert remote_control(e, csrf).status_code == 202
    card = card_of(e)
    assert card["remote_control_state"] == "unknown"
    assert card["remote_control_on_block_reason"] == "rc_unknown"
    assert card["remote_control_off_block_reason"] == "rc_unknown"
    t[0] += comp.RC_PENDING_SECONDS + 1
    card = card_of(e)
    assert card["remote_control_state"] == "off"
    assert card["remote_control_on_block_reason"] is None


def test_an_aged_reading_is_unknown(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Principle V: the reading carries when the pane said it; once older than the threshold,
    the card says unknown, with no link (item 5)."""
    from rubban.service import live
    from rubban.service.state import derive

    e, _fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    rec = e.board.reconciler
    launch = repo.get_launch(e.board.conn, e.launch_id)
    assert rec is not None and launch is not None
    seen = datetime(2099, 1, 1, 12, 0, tzinfo=UTC)
    rec.now = lambda: seen  # a frozen clock
    rec.rc[e.launch_id] = RcState("on", LINK, "api", observed_at=seen - timedelta(seconds=99))
    rec._pane_text(launch)  # pyright: ignore[reportPrivateUsage]  # nothing new: still on, read now
    assert rec.remote_control(launch).observed_at == seen

    def card_at(now: datetime) -> dict[str, object]:
        card = derive(repo.observations(e.board.conn, e.launch_id), launched_at=launch.started_at,
                      ended_at=None, last_opened_at=None, now=now)  # fmt: skip
        return live.card_json(e.board, launch, card, now)

    fresh = card_at(seen + timedelta(seconds=live.RC_STALE_SECONDS - 1))
    assert fresh["remote_control_state"] == "on" and fresh["remote_control"] is not None
    assert fresh["remote_control_observed_at"] == seen.isoformat()
    old = card_at(seen + timedelta(seconds=live.RC_STALE_SECONDS + 1))
    assert old["remote_control_state"] == "unknown"
    assert old["remote_control"] is None and old["remote_control_name"] is None
    assert old["remote_control_off_block_reason"] == "rc_unknown"
    assert old["remote_control_observed_at"] == seen.isoformat()


def test_the_whole_scrollback_is_read_only_now_and_then(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """While its startup banner is not seen, the whole scrollback is read every few ticks, not
    every tick (item 7)."""
    e, _fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    reads: list[int] = []

    def capture(session: str, window: str = "claude", history: int = 200) -> str | None:
        reads.append(history)
        return PROMPT

    monkeypatch.setattr(rec_mod.tmux, "capture", capture)
    monkeypatch.setattr(rec_mod.tmux, "history_complete", lambda s, w="claude": False)
    argv = '["claude", "--name=api", "--remote-control=api"]'
    e.board.conn.execute("UPDATE launch_record SET argv = ? WHERE id = ?", (argv, e.launch_id))
    launch = repo.get_launch(e.board.conn, e.launch_id)
    assert launch is not None
    t = [0.0]
    rec = Reconciler(e.board.conn, "demo")
    rec.monotonic = lambda: t[0]
    for _ in range(5):
        rec._pane_text(launch)  # pyright: ignore[reportPrivateUsage]
    assert reads.count(rec_mod.RC_FULL_HISTORY) == 1
    t[0] += rec_mod.RC_FULL_LOOK_EVERY
    rec._pane_text(launch)  # pyright: ignore[reportPrivateUsage]
    assert reads.count(rec_mod.RC_FULL_HISTORY) == 2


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


def test_a_double_click_on_turn_off_acts_once(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The second request reads the pane afresh under the lock: Remote Control is off by then,
    so it never types /remote-control again, which would turn it back on (akhiq E1)."""
    e, fake, csrf = panel_env(locs, tmp_path, monkeypatch)
    rs = concurrently(e, csrf, f"/api/v1/cards/{e.launch_id}/remote-control/off")
    assert sorted(r.status_code for r in rs) == [202, 409]
    assert {r.json().get("outcome") or r.json()["error"]["code"] for r in rs} == {
        "disconnected", "not_on",
    }  # fmt: skip
    assert [k for k, _ in fake.events].count("paste") == 1


@pytest.mark.parametrize(("prints", "code"), [(True, "already_on"), (False, "rc_unknown")])
def test_a_double_click_on_turn_on_acts_once(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, prints: bool, code: str
) -> None:
    """Its banner may not show yet when the second request looks: not known, never typed again."""
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    enter = fake.press_enter

    def turned_on(session: str, window: str = "claude") -> None:
        enter(session, window)
        fake.screen = (RC_ON if prints else "❯ /remote-control api\n") + PROMPT

    monkeypatch.setattr(comp.tmux, "press_enter", turned_on)
    rs = concurrently(e, csrf, f"/api/v1/cards/{e.launch_id}/remote-control")
    assert sorted(r.status_code for r in rs) == [202, 409]
    assert {r.json().get("outcome") or r.json()["error"]["code"] for r in rs} == {"requested", code}
    assert [k for k, _ in fake.events] == ["paste", "enter"]


# --- Who a turn answers (akhiq E2, W2) -------------------------------------------------------


def board_message_then(e: Env, csrf: str, *later: tuple[str, float, str | None]) -> None:
    """A board message delivered a minute ago, then hooks ``(kind, seconds after it, origin)``."""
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


def iso(t: datetime) -> str:
    return t.isoformat(timespec="milliseconds")


@pytest.mark.parametrize(
    "turn_end",
    [[("turn_ended", 5.0, None)], []],  # with its Stop, or with that hook lost
)
def test_a_prompt_typed_after_a_board_message_is_the_sessions(  # type: ignore[no-untyped-def]
    locs, tmp_path, monkeypatch, turn_end: list[tuple[str, float, str | None]]
) -> None:
    e, _fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    board_message_then(
        e, csrf, ("prompt_submitted", -0.05, "user"), *turn_end,
        ("prompt_submitted", 30.0, "user"), ("tool_started", 31.0, None),
    )  # fmt: skip
    assert card_of(e)["turn_from"] == {"kind": "session", "name": None}


def test_a_board_message_is_the_boards_whatever_its_text(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A board user typing a cross-session wrapper (here one naming the lead's real socket) never
    makes the turn the lead's."""
    e, _fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    board_message_then(
        e, csrf, ("prompt_submitted", 0.2, "message:lead"), ("tool_started", 1.0, None)
    )
    assert card_of(e)["turn_from"] == {"kind": "board", "name": None}
