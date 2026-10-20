"""SC-004 (002 T069): with 20 projects, 200 members, 5,000 conversations and 50,000 retained
messages, the conversation list, Home and search each answer in under 1 s. Run with -m perf."""

from __future__ import annotations

import random
import sqlite3
import time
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
    return conn


def timed(fn) -> float:  # type: ignore[no-untyped-def]
    t0 = time.monotonic()
    fn()
    return time.monotonic() - t0


def test_list_home_and_search_under_a_second(locs: paths.Locations, tmp_path: Path) -> None:
    conn = seed(locs, tmp_path)
    assert conn.execute("SELECT COUNT(*) FROM room_message").fetchone()[0] == 50_000
    auth.create_user(conn, "owner", PASSWORD)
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
    print("SC-004:", {k: f"{v:.3f}s" for k, v in results.items()})
    assert all(v < 1.0 for v in results.values()), results
