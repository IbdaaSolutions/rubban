from __future__ import annotations

import json
from pathlib import Path

from rubban import paths
from rubban.service.ingest import Ingest, observation_kind
from rubban.store import db, repo


def env(event: str, **kw: object) -> bytes:
    base: dict[str, object] = {
        "v": 1, "ws": "demo", "member": "api", "event": event,
        "received_at": "2099-01-01T12:00:00.000+00:00", "session_id": "s1", "cwd": "/w/api",
    }  # fmt: skip
    base.update(kw)
    return json.dumps(base).encode()


def setup(locs: paths.Locations) -> tuple[Ingest, str]:
    conn = db.connect(locs.database)
    lid = repo.record_launch(
        conn, workspace="demo", member="api", kind="member_session",
        tmux_session="rub_demo_api", tmux_window="claude", argv=["claude"], settings_path=None,
        cwd="/w/api",
    )  # fmt: skip
    return Ingest(conn), lid


def test_mapping() -> None:
    assert observation_kind(
        {"event": "Notification", "notification_type": "permission_prompt"}
    ) == ("notified:permission_prompt")
    assert observation_kind({"event": "StopFailure"}) == "turn_failed"
    assert observation_kind({"event": "SomethingNew"}) == "other"


def test_binds_first_session_and_keeps_strangers_unbound(locs: paths.Locations) -> None:
    ing, lid = setup(locs)
    assert ing.handle(env("SessionStart", session_title="api", source="startup"))
    assert repo.get_launch(ing.conn, lid).claude_session_id == "s1"  # type: ignore[union-attr]
    ing.handle(env("Stop", session_id="someone-else"))
    rows = ing.conn.execute(
        "SELECT kind, launch_id FROM observation ORDER BY received_at"
    ).fetchall()
    assert [(r["kind"], r["launch_id"]) for r in rows] == [
        ("session_started", lid),
        ("turn_ended", None),
    ]


def test_clear_rebinds_only_with_matching_title(locs: paths.Locations) -> None:
    ing, lid = setup(locs)
    ing.handle(env("SessionStart", session_title="api"))
    ing.handle(env("SessionStart", session_id="s2", session_title="not-api"))
    assert repo.get_launch(ing.conn, lid).claude_session_id == "s1"  # type: ignore[union-attr]
    ing.handle(env("SessionStart", session_id="s2", session_title="api", source="clear"))
    assert repo.get_launch(ing.conn, lid).claude_session_id == "s2"  # type: ignore[union-attr]


def test_origin_kept_only_for_prompts(locs: paths.Locations) -> None:
    ing, lid = setup(locs)
    ing.handle(env("SessionStart", session_title="api"))
    ing.handle(env("UserPromptSubmit", prompt_origin="message:uds:/tmp/x.sock", prompt_id="p1"))
    ing.handle(env("Stop", prompt_origin="message:bogus"))
    obs = repo.observations(ing.conn, lid)
    assert [(o.kind, o.origin) for o in obs] == [
        ("session_started", None),
        ("prompt_submitted", "message:uds:/tmp/x.sock"),
        ("turn_ended", None),
    ]


def test_invalid_envelopes_dropped(locs: paths.Locations) -> None:
    ing, _ = setup(locs)
    for bad in (b"not json", b"[]", json.dumps({"v": 2}).encode(), env("Stop", ws="")):
        assert not ing.handle(bad)
    assert ing.conn.execute("SELECT COUNT(*) FROM observation").fetchone()[0] == 0


def test_spool_replay_keeps_original_times(locs: paths.Locations) -> None:
    ing, lid = setup(locs)
    spool = locs.spool / "demo.jsonl"
    paths.ensure_private_dir(spool.parent)
    spool.write_bytes(
        env("SessionStart", session_title="api")
        + b"\n"
        + env("Stop", received_at="2099-01-01T12:05:00.000+00:00")
        + b"\n"
    )
    assert ing.replay_spool(locs.spool) == 2
    obs = repo.observations(ing.conn, lid)
    assert [o.at.isoformat() for o in obs] == [
        "2099-01-01T12:00:00+00:00",
        "2099-01-01T12:05:00+00:00",
    ]
    assert not spool.exists() and not list(Path(locs.spool).glob("*.replaying"))


def test_stale_or_untitled_events_never_bind(locs: paths.Locations) -> None:
    ing, lid = setup(locs)
    ing.handle(env("Stop", received_at="2000-01-01T00:00:00.000+00:00"))  # old spooled event
    ing.handle(
        env("SessionStart", session_title="api", received_at="2000-01-01T00:00:00.000+00:00")
    )
    ing.handle(env("Stop"))  # fresh, but no title: cannot prove it is our process
    assert repo.get_launch(ing.conn, lid).claude_session_id is None  # type: ignore[union-attr]
    ing.handle(env("SessionStart", session_title="api"))
    assert repo.get_launch(ing.conn, lid).claude_session_id == "s1"  # type: ignore[union-attr]


def test_binding_requires_the_launch_folder(locs: paths.Locations) -> None:
    ing, lid = setup(locs)
    ing.handle(env("SessionStart", session_title="api", cwd="/somewhere/else"))
    assert repo.get_launch(ing.conn, lid).claude_session_id is None  # type: ignore[union-attr]
    ing.handle(env("SessionStart", session_title="api"))
    assert repo.get_launch(ing.conn, lid).claude_session_id == "s1"  # type: ignore[union-attr]
