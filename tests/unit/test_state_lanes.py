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


def test_a_late_background_subagent_stop_leaves_a_finished_turn_finished() -> None:
    # MEASURED shape: Stop, then 2 s later SubagentStop under a prompt id seen nowhere else.
    turn = [*START, o("prompt_submitted", 3, "a"), o("turn_ended", 10, "a")]
    obs = [*turn, o("subagent_stopped", 12, "bg")]
    assert card(obs, now=4000).lane is Lane.READY_TO_REVIEW
    stale = card([*START, o("prompt_submitted", 3, "a"), o("tool_completed", 4, "a")], now=4000)
    assert (stale.lane, stale.reason, stale.acting_lane()) == (Lane.UNKNOWN, "stale", Lane.WORKING)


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
        "session_lock": None, "retry_block_reason": "not_rate_limited",
        "rate_limit_resets_at": None,
        # 010 FR-021: not running, so no mode is vouched for.
        "permission_mode": {"value": None, "source": None, "at": None, "age_seconds": None},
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


def test_rate_limited_clears_on_the_next_activity() -> None:
    """008 T108 (research U8): Rate-limited is a failed turn with ``rate_limit``; the next prompt
    or tool use opens a new turn, and the card is no longer Rate-limited."""
    failed = [*START, o("prompt_submitted", 10, "p1"),
              o("turn_failed", 11, "p1", detail="rate_limit")]  # fmt: skip
    c = card(failed)
    assert (c.error, c.reason) == (True, "rate_limit")
    for nxt in (o("prompt_submitted", 20, "p2"), o("tool_started", 20, "p2")):
        c = card([*failed, nxt], now=25)
        assert c.lane is Lane.WORKING and not c.error and c.reason != "rate_limit"


# --- 004 US3: progress from the tool hooks (research P5.5) ----------------------------------


def progress(obs: list[Obs], now: float = 100) -> dict[str, object] | None:
    from rubban.service.live import progress as live_progress

    return live_progress(card(obs, now=now), obs, at(now))


def test_progress_counts_the_current_prompts_tools_and_names_the_last() -> None:
    obs = [*START, o("prompt_submitted", 10, "p1"),
           o("tool_started", 11, "p1", tool="Read"), o("tool_completed", 12, "p1", tool="Read"),
           o("tool_started", 13, "p1", tool="Grep"), o("tool_completed", 14, "p1", tool="Grep"),
           o("tool_started", 15, "p1", tool="Bash")]  # fmt: skip
    assert progress(obs) == {"tool": "Bash", "count": 3, "since": at(10).isoformat()}
    # Between tools: still the last observed one (no "running" claim, P5.5).
    obs += [o("tool_completed", 16, "p1", tool="Bash")]
    assert progress(obs) == {"tool": "Bash", "count": 3, "since": at(10).isoformat()}


def test_progress_before_any_tool_is_zero_with_no_tool() -> None:
    obs = [*START, o("prompt_submitted", 10, "p1")]
    assert progress(obs) == {"tool": None, "count": 0, "since": at(10).isoformat()}


def test_progress_ignores_a_delayed_event_from_the_previous_turn() -> None:
    obs = [*START, o("prompt_submitted", 10, "A"), o("tool_started", 11, "A", tool="Read"),
           o("turn_ended", 12, "A"), o("prompt_submitted", 20, "B"),
           o("tool_started", 21, "B", tool="Grep"),
           o("tool_started", 22, "A", tool="Edit")]  # A's late PreToolUse  # fmt: skip
    assert progress(obs) == {"tool": "Grep", "count": 1, "since": at(20).isoformat()}


def test_progress_counts_parallel_calls_to_the_same_tool() -> None:
    obs = [*START, o("prompt_submitted", 10, "p"),
           *(o("tool_started", 11 + i * 0.01, "p", tool="Read") for i in range(4)),
           o("tool_completed", 12, "p", tool="Read")]  # fmt: skip
    assert progress(obs) == {"tool": "Read", "count": 4, "since": at(10).isoformat()}


def test_progress_stays_through_a_permission_wait() -> None:
    obs = [*START, o("prompt_submitted", 10, "p"), o("tool_started", 11, "p", tool="Read"),
           o("permission_requested", 12, "p", tool="Bash")]  # fmt: skip
    assert card(obs).lane is Lane.WAITING_ON_ME
    assert progress(obs) == {"tool": "Read", "count": 1, "since": at(10).isoformat()}


def test_progress_starts_again_after_clear() -> None:
    old = [*START, o("prompt_submitted", 10, "A"), o("tool_started", 11, "A", tool="Read")]
    cleared = [*old, o("session_started", 30)]
    assert progress(cleared) is None  # a fresh conversation with no turn yet
    # A prompt id the old conversation used again is not the old turn's tools.
    again = [*cleared, o("prompt_submitted", 40, "A"), o("tool_started", 41, "A", tool="Grep")]
    assert progress(again) == {"tool": "Grep", "count": 1, "since": at(40).isoformat()}


def test_progress_is_none_once_the_turn_ends() -> None:
    obs = [*START, o("prompt_submitted", 10, "p"), o("tool_started", 11, "p", tool="Read"),
           o("turn_ended", 12, "p")]  # fmt: skip
    assert progress(obs) is None
    assert progress([*START]) is None  # never a turn


def test_progress_of_a_stale_card_is_kept_with_the_card_saying_stale() -> None:
    """Principle V: the card says stale with its age; progress carries only what was seen."""
    obs = [*START, o("prompt_submitted", 10, "p"), o("tool_started", 10.5, "p", tool="Read"),
           o("tool_completed", 11, "p", tool="Read")]  # fmt: skip
    later = 11 + 31 * 60
    assert card(obs, now=later).reason == "stale"
    assert progress(obs, now=later) == {"tool": "Read", "count": 1, "since": at(10).isoformat()}


def test_progress_with_a_prompt_id_needs_the_same_id() -> None:
    """An observation without the current prompt's id is not this turn's, whatever its time; the
    time fallback is only for a legacy turn whose prompt carries no id."""
    obs = [*START, o("prompt_submitted", 10, "B"), o("tool_started", 11, "B", tool="Grep"),
           o("tool_started", 12, None, tool="Edit")]  # fmt: skip
    assert progress(obs) == {"tool": "Grep", "count": 1, "since": at(10).isoformat()}
    legacy = [
        *START,
        o("prompt_submitted", 10),
        o("tool_started", 9, "x", tool="Read"),
        o("tool_started", 11, "x", tool="Edit"),
        o("tool_started", 12, None, tool="Grep"),
    ]
    assert progress(legacy) == {"tool": "Grep", "count": 2, "since": at(10).isoformat()}


def test_progress_with_a_tool_counts_at_least_one() -> None:
    """Only a PostToolUse was observed (its PreToolUse lost): one tool, never "0 tools"."""
    obs = [*START, o("prompt_submitted", 10, "p"), o("tool_completed", 11, "p", tool="Read")]
    assert progress(obs) == {"tool": "Read", "count": 1, "since": at(10).isoformat()}


def test_two_queued_prompts_taken_as_one_turn_end_together() -> None:
    # Claude Code may run two prompts submitted together as one turn and end only the later id.
    obs = [*START, o("prompt_submitted", 10, "a"), o("prompt_submitted", 10.3, "b"),
           o("turn_ended", 13, "b")]  # fmt: skip
    assert card(obs, now=20, opened=15).lane is Lane.IDLE
