"""A board app over a real state database, for API contract tests (no network)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rubban import paths
from rubban.config import models as cfg
from rubban.launch import lock
from rubban.service import auth
from rubban.service.app import Board, create_app
from rubban.store import db, repo

PASSWORD = "correct horse battery staple"


@dataclass
class Env:
    board: Board
    client: TestClient
    owner: auth.User
    other: auth.User
    launch_id: str

    def login(self, username: str = "owner", client: TestClient | None = None) -> str:
        c = client or self.client
        r = c.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
        assert r.status_code == 200, r.text
        return r.json()["csrf"]


def make_env(locs: paths.Locations, tmp_path: Path, service: cfg.Service | None = None) -> Env:
    conn = db.connect(locs.database)
    ws = cfg.Workspace.model_validate(
        {
            "name": "demo",
            "root": str(tmp_path / "ws"),
            "members": [{"name": "api", "path": str(tmp_path / "ws" / "api")}],
        }
    )
    cfg.save_workspace(locs, ws)
    lock.acquire(locs, "demo")
    lid = repo.record_launch(
        conn, workspace="demo", member="api", kind="member_session", tmux_session="rub_demo_api",
        tmux_window="claude", argv=["claude"], settings_path=None, cwd=str(tmp_path / "ws" / "api"),
    )  # fmt: skip
    owner = auth.create_user(conn, "owner", PASSWORD)
    other = auth.create_user(conn, "brother", PASSWORD)
    board = Board(conn=conn, locs=locs, service=service or cfg.Service())
    client = TestClient(create_app(board), base_url="http://testserver")
    return Env(board, client, owner, other, lid)


@pytest.fixture
def env(locs: paths.Locations, tmp_path: Path) -> Iterator[Env]:
    yield make_env(locs, tmp_path)


@pytest.fixture
def client(locs: paths.Locations, ws: cfg.Workspace, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    conn = db.connect(locs.database)
    auth.create_user(conn, "owner", PASSWORD)
    board = Board(conn=conn, locs=locs, service=cfg.Service())
    c = TestClient(create_app(board), base_url="http://testserver")
    r = c.post("/api/v1/auth/login", json={"username": "owner", "password": PASSWORD})
    c.headers["x-rubban-csrf"] = r.json()["csrf"]
    yield c, board
