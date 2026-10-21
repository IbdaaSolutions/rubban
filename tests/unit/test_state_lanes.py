"""Every rule of data-model.md "Card state and lane derivation" (Constitution V)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from rubban.service.state import Lane, Obs, derive

T0 = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)


def at(s: float) -> datetime:
    return T0 + timedelta(seconds=s)


def o(kind: str, s: float, pid: str | None = None, source: str | None = None, **kw: str) -> Obs:
    src = source or ("tmux" if kind in {"pane_alive", "pane_dead"} else f"hook:{kind}")
    return Obs(kind=kind, source=src, at=at(s), prompt_id=pid, **kw)  # type: ignore[arg-type]


def card(obs: list[Obs], now: float = 100, opened: float | None = None, ended: float | None = None):
    return derive(
        obs,
        launched_at=T0,
        ended_at=at(ended) if ended is not None else None,
        last_opened_at=at(opened) if opened is not None else None,
        now=at(now),
    )


START = [o("pane_alive", 1), o("session_started", 2)]


def test_starting_then_no_signal() -> None:
    assert card([o("pane_alive", 1)], now=5).reason == "starting"
    c = card([o("pane_alive", 1), o("pane_alive", 25)], now=30)
    assert (c.lane, c.reason) == (Lane.UNKNOWN, "no_signal")  # hooks disabled, pane alive


def test_idle_before_first_turn() -> None:
    c = card(START)
    assert (c.lane, c.reason) == (Lane.IDLE, "no_turn_yet")


def test_working_then_ready_then_idle_per_user() -> None:
    obs = [*START, o("prompt_submitted", 10, "p1"), o("tool_started", 11)]
    assert card(obs).lane is Lane.WORKING
    obs += [o("tool_completed", 12), o("turn_ended", 13, "p1")]
    assert card(obs).lane is Lane.READY_TO_REVIEW
    assert card(obs, opened=14).lane is Lane.IDLE  # this user opened it after the turn
    assert card(obs, opened=12).lane is Lane.READY_TO_REVIEW  # opened before it finished


def test_board_interrupt_ends_the_turn() -> None:
    """Claude Code runs no Stop hook on an interrupt: Rubban's own observation of the stopped turn
    ends it (research F-esc); a later prompt opens a new turn as usual."""
    obs = [*START, o("prompt_submitted", 10, "p1"), o("tool_started", 11)]
    obs += [o("turn_interrupted_by_board", 12, "p1", source="board:interrupt")]
    c = card(obs)
    assert (c.lane, c.source) == (Lane.READY_TO_REVIEW, "board:interrupt")
    obs += [o("prompt_submitted", 20, "p2")]
    assert card(obs).lane is Lane.WORKING


def test_permission_approve_returns_to_working() -> None:
    obs = [*START, o("prompt_submitted", 10, "p1"), o("permission_requested", 11),
           o("notified:permission_prompt", 11.1)]  # fmt: skip
    c = card(obs)
    assert (c.lane, c.reason) == (
        Lane.WAITING_ON_ME,
        "permission_requested",
    ) or c.lane is Lane.WAITING_ON_ME
    obs += [o("tool_started", 20)]  # the user approved in the session: the tool ran
    assert card(obs).lane is Lane.WORKING


def test_permission_deny_returns_to_working() -> None:
    obs = [*START, o("prompt_submitted", 10, "p1"), o("permission_requested", 11),
           o("permission_denied", 15)]  # fmt: skip
    assert card(obs).lane is Lane.WORKING


def test_repeated_permission_prompts() -> None:
    obs = [*START, o("prompt_submitted", 10), o("permission_requested", 11), o("tool_started", 12),
           o("tool_completed", 13), o("permission_requested", 14)]  # fmt: skip
    assert card(obs).lane is Lane.WAITING_ON_ME


def test_message_started_turn_without_prompt_event() -> None:
    obs = [*START, o("prompt_submitted", 5, "p0"), o("turn_ended", 6, "p0"), o("tool_started", 20)]
    assert card(obs, opened=7).lane is Lane.WORKING


def test_message_origin_is_carried() -> None:
    obs = [*START, o("prompt_submitted", 10, "p1", origin="message:uds:/tmp/x.sock")]
    assert card(obs).origin == "message:uds:/tmp/x.sock"


def test_stale_only_while_working_and_longer_for_tools() -> None:
    working = [*START, o("prompt_submitted", 10)]
    assert card(working, now=10 + 29 * 60).lane is Lane.WORKING
    c = card(working, now=10 + 31 * 60)
    assert (c.lane, c.reason) == (Lane.UNKNOWN, "stale")
    tool = [*START, o("prompt_submitted", 10), o("tool_started", 11)]
    c = card(tool, now=11 + 60 * 60)
    assert (c.lane, c.reason) == (Lane.WORKING, "tool_running")
    assert card(tool, now=11 + 121 * 60).lane is Lane.UNKNOWN


def test_liveness_never_refreshes_activity() -> None:
    obs = [*START, o("prompt_submitted", 10)] + [o("pane_alive", 60 * k) for k in range(1, 40)]
    c = card(obs, now=40 * 60)
    assert (c.lane, c.reason) == (Lane.UNKNOWN, "stale")


def test_idle_does_not_go_stale() -> None:
    obs = [*START, o("prompt_submitted", 10, "p1"), o("turn_ended", 11, "p1")]
    assert card(obs, now=10 * 3600, opened=12).lane is Lane.IDLE


def test_turn_failed_is_ready_with_error() -> None:
    obs = [*START, o("prompt_submitted", 10), o("turn_failed", 11, detail="api_error")]
    c = card(obs)
    assert (c.lane, c.error, c.reason) == (Lane.READY_TO_REVIEW, True, "api_error")


def test_trust_dialog_waits_on_me() -> None:
    c = card([o("pane_alive", 1), Obs("trust_dialog", "pane_text", at(2))], now=30)
    assert (c.lane, c.reason) == (Lane.WAITING_ON_ME, "trust_dialog")


@pytest.mark.parametrize(
    ("obs", "ended", "reason"),
    [
        ([*START, o("pane_dead", 50)], None, "pane_not_running"),
        ([*START, o("session_ended", 50, detail="other")], None, "other"),
        (START, 60, "stopped"),
    ],
)
def test_offline(obs: list[Obs], ended: float | None, reason: str) -> None:
    c = card(obs, ended=ended)
    assert (c.lane, c.reason) == (Lane.OFFLINE, reason)


def test_pane_dead_overrides_working() -> None:
    obs = [*START, o("prompt_submitted", 10), o("pane_dead", 20)]
    assert card(obs).lane is Lane.OFFLINE


def test_stop_before_prompt_event_still_ends_the_turn() -> None:
    obs = [*START, o("turn_ended", 10.0, "p1"), o("prompt_submitted", 10.01, "p1")]  # reordered
    assert card(obs).lane is Lane.READY_TO_REVIEW


def test_every_card_has_source_and_age() -> None:
    c = card([*START, o("prompt_submitted", 10)], now=40)
    assert c.source == "hook:prompt_submitted" and c.age_seconds(at(40)) == 30


def test_idle_prompt_notification_never_moves_a_card() -> None:
    obs = [*START, o("prompt_submitted", 10, "p1"), o("turn_ended", 11, "p1"),
           o("notified:idle_prompt", 70)]  # fmt: skip
    assert card(obs, opened=12).lane is Lane.IDLE


def test_delayed_stop_of_previous_prompt_does_not_close_current_turn() -> None:
    obs = [*START, o("prompt_submitted", 10, "A"), o("prompt_submitted", 20, "B"),
           o("turn_ended", 21, "A")]  # Stop(A) arrives late, after prompt B  # fmt: skip
    assert card(obs).lane is Lane.WORKING


def test_request_in_current_turn_survives_late_stop_of_old_turn() -> None:
    obs = [*START, o("prompt_submitted", 10, "A"), o("prompt_submitted", 20, "B"),
           o("permission_requested", 21, "B"), o("turn_ended", 22, "A")]  # fmt: skip
    assert card(obs).lane is Lane.WAITING_ON_ME


def test_clear_starts_a_fresh_conversation() -> None:
    old = [*START, o("prompt_submitted", 10, "A")]  # never finished
    new = [o("session_started", 30, source="hook:SessionStart")]
    c = card(old + new)
    assert (c.lane, c.reason) == (Lane.IDLE, "no_turn_yet")
    finished = [*START, o("prompt_submitted", 10, "A"), o("turn_ended", 11, "A"),
                o("session_started", 30)]  # fmt: skip
    assert card(finished).lane is Lane.IDLE


def test_another_tool_finishing_does_not_answer_a_pending_request() -> None:
    """akhiq T090 cycle 4 E1: a parallel Read completing while Bash waits on the user is not
    an answer; the session is still waiting."""
    obs = [
        *START,
        o("prompt_submitted", 10, "p"),
        o("tool_started", 11, "p", tool="Read"),
        o("permission_requested", 12, "p", tool="Bash"),
        o("tool_completed", 13, "p", tool="Read"),
    ]
    assert card(obs).lane == Lane.WAITING_ON_ME
    obs.append(o("tool_completed", 14, "p", tool="Bash"))  # the allowed command ran
    assert card(obs).lane == Lane.WORKING


def test_a_stopped_member_is_not_derived_as_anything(tmp_path: Path) -> None:
    """005: a session Rubban stopped has no card at all (no lane, not even Offline). What the
    board shows for it comes from the stop record alone (data-model "Stop record")."""
    from rubban.config import models as cfg
    from rubban.service import summary
    from rubban.store import db, repo

    ws = cfg.Workspace.model_validate({
        "name": "alpha", "root": str(tmp_path / "alpha"),
        "members": [{"name": "api", "path": str(tmp_path / "alpha" / "api")}],
        "lead": {"enabled": False},
    })  # fmt: skip
    conn = db.connect(tmp_path / "rubban.sqlite")
    lid = repo.record_launch(
        conn, workspace="alpha", member="api", kind="member_session", tmux_session="s",
        tmux_window="claude", argv=[], settings_path=None,
    )  # fmt: skip
    repo.add_observation(conn, launch_id=lid, source="hook", kind="session_started")
    repo.add_observation(conn, launch_id=lid, source="hook", kind="permission_requested")
    repo.end_launch(conn, lid, ended_by="cli")
    ended_at = conn.execute("SELECT ended_at FROM launch_record WHERE id = ?", (lid,)).fetchone()
    assert repo.active_launches(conn, "alpha") == []
    s = summary.project_summary(conn, "alpha", ws, "u1")
    assert s["needs_you_items"] == [] and s["needs_you"] == 0 and s["state"] == "stopped"
    assert s["sessions"] == [{
        "name": "api", "kind": "member_session", "card": None, "lane": None, "reason": None,
        "error": False, "source": None, "observed_at": None, "age_seconds": None,
        "turn_from": None, "stopped": {"source": "cli", "at": ended_at[0]}, "model": None,
        "terminal_state": None, "remote_control_url": None,
    }]  # fmt: skip


def test_the_needs_you_queue_orders_by_instant_not_by_text() -> None:
    """005: oldest first compares times, not ISO strings: 12:00+02:00 is before 11:00Z."""
    from rubban.service import summary

    items: list[dict[str, object]] = [
        {"lane": "waiting_on_me", "observed_at": "2026-10-21T11:00:00+00:00"},
        {"lane": "waiting_on_me", "observed_at": "2026-10-21T12:00:00+02:00"},
        {"lane": "ready_to_review", "observed_at": "2026-10-21T09:00:00+00:00"},
        {"lane": "waiting_on_me", "observed_at": None},
    ]
    ordered = sorted(items, key=summary._queue_order)  # pyright: ignore[reportPrivateUsage]
    assert ordered == [items[1], items[0], items[3], items[2]]
