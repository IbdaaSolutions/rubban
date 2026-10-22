"""SC-004 (002 T069): with 20 projects, 200 members, 5,000 conversations and 50,000 retained
messages, the conversation list, Home and search each answer in under 1 s. Run with -m perf.

005: 100 of those sessions are running, each with its own observations (several finished turns,
then one working or waiting on a permission request) and a last-opened time, so Home measures
the per-session summary (card, ``turn_from``, ``pending_request``, ``last_opened``)."""

from __future__ import annotations

import random
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rubban import paths
from rubban.config import models as cfg
from rubban.service import auth
from rubban.service.app import Board, create_app
from rubban.store import db, repo
from tests.contract.conftest import PASSWORD

pytestmark = pytest.mark.perf

WORDS = ["refund", "invoice", "deploy", "login", "pricing", "cache", "schema", "token",
         "export", "رمز", "الأسعار", "النشر"]  # fmt: skip


def seed(locs: paths.Locations, tmp_path: Path) -> sqlite3.Connection:
    conn = db.connect(locs.database)
    rng = random.Random(7)
    for p in range(20):
        name = f"proj-{p:02d}"
        members = [{"name": f"m{m:02d}", "path": str(tmp_path / name / f"m{m:02d}")}
                   for m in range(10)]  # fmt: skip
        cfg.save_workspace(locs, cfg.Workspace.model_validate(
            {"name": name, "root": str(tmp_path / name), "members": members}))  # fmt: skip
    rows = []
    with repo.transaction(conn):
        for i in range(5000):
            p, m = i % 20, (i // 20) % 10
            day = 1 + i % 28
            cid = repo.create_conversation(
                conn, workspace=f"proj-{p:02d}", member=f"m{m:02d}", folder=f"/w/{p}/{m}",
                state="stopped", title=f"{rng.choice(WORDS)} task {i}", title_source="user",
                at=f"2026-09-{day:02d}T10:00:00.000+00:00",
            )  # fmt: skip
            rows.append(cid)
            for j in range(10):
                text = " ".join(rng.choice(WORDS) for _ in range(12))
                repo.add_conversation_message(
                    conn, conversation_id=cid, author="agent" if j % 2 else "user", text=text,
                    created_at=f"2026-09-{day:02d}T10:{j:02d}:00.000+00:00",
                    max_age_days=None, max_messages=None,
                )  # fmt: skip
        seed_running(conn)
    return conn


RUNNING_PER_PROJECT = 5  # 20 projects x 5 members = 100 running sessions


def seed_running(conn: sqlite3.Connection) -> None:
    """100 running member sessions, each with its own observations: started, eight finished
    turns, then a turn in progress; every third is waiting on a permission request."""
    # Recent enough that a plain working turn would not read as stale (STALE_WORKING is 30 min).
    base = datetime.now(UTC) - timedelta(minutes=5)

    def stamp(i: int, k: int) -> str:
        return (base + timedelta(seconds=i * 3 + k)).isoformat(timespec="milliseconds")

    for i in range(20 * RUNNING_PER_PROJECT):
        p, m = i % 20, i // 20
        lid = repo.record_launch(
            conn, workspace=f"proj-{p:02d}", member=f"m{m:02d}", kind="member_session",
            tmux_session=f"rub-proj-{p:02d}-m{m:02d}", tmux_window="claude", argv=[],
            settings_path=None,
        )  # fmt: skip
        events: list[tuple[str, str, dict[str, object]]] = [
            ("pane_alive", "tmux", {}), ("session_started", "hook", {})
        ]  # fmt: skip
        for t in range(8):
            read = {"prompt_id": f"p{t}", "detail": {"tool_name": "Read"}}
            events += [("prompt_submitted", "hook", {"prompt_id": f"p{t}", "origin": "user"}),
                       ("tool_started", "hook", read), ("tool_completed", "hook", read),
                       ("turn_ended", "hook", {"prompt_id": f"p{t}"})]  # fmt: skip
        asker = "message:lead" if i % 2 else "user"
        events.append(("prompt_submitted", "hook", {"prompt_id": "now", "origin": asker}))
        if i % 3 == 0:
            events.append(("permission_requested", "hook",
                           {"prompt_id": "now", "detail": {"tool_name": "Bash"}}))  # fmt: skip
        else:
            events.append(("tool_started", "hook",
                           {"prompt_id": "now", "detail": {"tool_name": "Edit"}}))  # fmt: skip
        for k, (kind, source, kw) in enumerate(events):
            repo.add_observation(conn, launch_id=lid, source=source, kind=kind,
                                 received_at=stamp(i, k), **kw)  # type: ignore[arg-type]  # fmt: skip


def timed(fn) -> float:  # type: ignore[no-untyped-def]
    t0 = time.monotonic()
    fn()
    return time.monotonic() - t0


def test_list_home_and_search_under_a_second(locs: paths.Locations, tmp_path: Path) -> None:
    conn = seed(locs, tmp_path)
    assert conn.execute("SELECT COUNT(*) FROM room_message").fetchone()[0] == 50_000
    running = "SELECT COUNT(*) FROM launch_record WHERE ended_at IS NULL"
    assert conn.execute(running).fetchone()[0] == 20 * RUNNING_PER_PROJECT
    owner = auth.create_user(conn, "owner", PASSWORD)
    with repo.transaction(conn):
        for (lid,) in conn.execute("SELECT id FROM launch_record").fetchall():
            repo.mark_opened(conn, owner.id, lid)
    c = TestClient(create_app(Board(conn=conn, locs=locs, service=cfg.Service())),
                   base_url="http://testserver")  # fmt: skip
    c.post("/api/v1/auth/login", json={"username": "owner", "password": PASSWORD})

    def get(path: str, **params: str) -> float:
        return timed(lambda: c.get(path, params=params).raise_for_status())

    results = {
        "list": get("/api/v1/projects/proj-03/conversations"),
        "list_member": get("/api/v1/projects/proj-03/conversations", member="m04"),
        "home": get("/api/v1/projects"),
        "search": get("/api/v1/search", q="refund"),
        "search_ar": get("/api/v1/search", q="الأسعار"),
        "search_rare": get("/api/v1/search", q="task 4999"),
    }
    home = c.get("/api/v1/projects").json()["projects"]
    assert sum(int(r["needs_you"]) for r in home) >= 20 * RUNNING_PER_PROJECT // 3
    assert sum(len(r["sessions"]) for r in home) >= 20 * RUNNING_PER_PROJECT
    print("SC-004:", {k: f"{v:.3f}s" for k, v in results.items()})
    assert all(v < 1.0 for v in results.values()), results


def seed_usage(locs: paths.Locations, tmp_path: Path) -> sqlite3.Connection:
    """008: 20 projects, 5,000 conversations, each with its own session, kept reading and
    Stop observations, and 50,000 daily amounts over 90 days across two models."""
    conn = db.connect(locs.database)
    for p in range(20):
        name = f"proj-{p:02d}"
        members = [{"name": f"m{m:02d}", "path": str(tmp_path / name / f"m{m:02d}")}
                   for m in range(10)]  # fmt: skip
        cfg.save_workspace(locs, cfg.Workspace.model_validate(
            {"name": name, "root": str(tmp_path / name), "members": members,
             "show_cost": True}))  # fmt: skip
    today = datetime.now().astimezone()
    with repo.transaction(conn):
        launches = {
            (p, m): repo.record_launch(
                conn, workspace=f"proj-{p:02d}", member=f"m{m:02d}", kind="member_session",
                tmux_session=f"rub-proj-{p:02d}-m{m:02d}", tmux_window="claude", argv=[],
                settings_path=None,
            )
            for p in range(20) for m in range(10)
        }  # fmt: skip
        daily: list[tuple[object, ...]] = []
        samples: list[tuple[object, ...]] = []
        stops: list[tuple[object, ...]] = []
        for i in range(5000):
            p, m = i % 20, (i // 20) % 10
            lid, sid = launches[(p, m)], f"{i:08x}-3f40-4a5b-9c6d-7e8f90a1b2c3"
            cid = repo.create_conversation(
                conn, workspace=f"proj-{p:02d}", member=f"m{m:02d}", folder=f"/w/{p}/{m}",
                state="stopped", title=f"task {i}", title_source="user",
                claude_session_id=sid, bound_source="hook",
            )  # fmt: skip
            repo.link_launch(conn, lid, cid, sid, at=(today - timedelta(days=90)).isoformat())
            for k in range(10):
                at = (today - timedelta(days=(i + k * 9) % 90)).isoformat()
                daily.append((sid, at[:10], ("opus", "sonnet")[k % 2], 0, cid, lid,
                              f"proj-{p:02d}", f"m{m:02d}", at, 0.1, 10, 2, 60_000))  # fmt: skip
            samples.append((sid, lid, cid, today.isoformat(), "opus", 1.0, 100, 20, 600_000,
                            40_000, 10, 5_000, 30_000))  # fmt: skip
            for k in range(2):
                stops.append((db.new_id(), lid, "hook:Stop", "turn_ended",
                              (today - timedelta(hours=k)).isoformat(), sid))  # fmt: skip
        conn.executemany(
            "INSERT INTO usage_daily (session_id, day, model, utc_offset_min, conversation_id,"
            " launch_id, workspace, member, at, cost_usd, lines_added, lines_removed,"
            " duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            daily,
        )
        conn.executemany(
            "INSERT INTO usage_sample (session_id, launch_id, conversation_id, at, model,"
            " cost_usd, lines_added, lines_removed, duration_ms, context_tokens, cur_input,"
            " cur_cache_write, cur_cache_read) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            samples,
        )
        conn.executemany(
            "INSERT INTO observation (id, launch_id, source, kind, received_at,"
            " claude_session_id) VALUES (?, ?, ?, ?, ?, ?)",
            stops,
        )
    return conn


def test_the_usage_page_answers_under_a_second(locs: paths.Locations, tmp_path: Path) -> None:
    """008 (review): the usage page's batched reads at 20 projects, 5,000 conversations and
    50,000 daily rows, for every range and with filters, each under 1 s."""
    conn = seed_usage(locs, tmp_path)
    assert conn.execute("SELECT COUNT(*) FROM usage_daily").fetchone()[0] == 50_000
    auth.create_user(conn, "owner", PASSWORD)
    c = TestClient(create_app(Board(conn=conn, locs=locs, service=cfg.Service())),
                   base_url="http://testserver")  # fmt: skip
    c.post("/api/v1/auth/login", json={"username": "owner", "password": PASSWORD})

    def get(**params: str) -> float:
        return timed(lambda: c.get("/api/v1/usage", params=params).raise_for_status())

    results = {
        "all": get(range="all"),
        "30d": get(range="30d"),
        "7d": get(range="7d"),
        "all_model": get(range="all", model="sonnet"),
        "all_search": get(range="all", q="task 4"),
        "project_member": get(range="all", project="proj-03", member="m04"),
    }
    u = c.get("/api/v1/usage", params={"range": "all"}).json()
    assert len(u["conversations"]) == 5000 and u["without_usage"] == 0
    assert all(r["turns"] == 2 for r in u["conversations"])
    print("SC-004 usage:", {k: f"{v:.3f}s" for k, v in results.items()})
    assert all(v < 1.0 for v in results.values()), results
