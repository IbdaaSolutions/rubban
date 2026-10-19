from __future__ import annotations

import json
import sqlite3
import stat
import uuid
from pathlib import Path

import pytest

from rubban.store import db


def test_connect_creates_private_db_with_schema(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "s" / "rubban.sqlite")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {
        "launch_record",
        "observation",
        "card_view",
        "board_user",
        "auth_session",
        "auth_failure",
        "composer_entry",
    } <= tables
    assert stat.S_IMODE((tmp_path / "s" / "rubban.sqlite").stat().st_mode) == 0o600


def test_migrate_is_idempotent(tmp_path: Path) -> None:
    p = tmp_path / "rubban.sqlite"
    db.connect(p).close()
    db.connect(p).close()


def test_ids_are_uuid7() -> None:
    assert uuid.UUID(db.new_id()).version == 7


def test_theme_constraint(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "rubban.sqlite")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO board_user (id, username, display_name, theme, created_at)"
            " VALUES (?, 'a', 'A', 'neon', ?)",
            (db.new_id(), db.now()),
        )


def test_single_owner(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "rubban.sqlite")
    for name in ("a", "b"):
        if name == "b":
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO board_user (id, username, display_name, is_owner, created_at)"
                    " VALUES (?, ?, ?, 1, ?)",
                    (db.new_id(), name, name, db.now()),
                )
        else:
            conn.execute(
                "INSERT INTO board_user (id, username, display_name, is_owner, created_at)"
                " VALUES (?, ?, ?, 1, ?)",
                (db.new_id(), name, name, db.now()),
            )


def test_clean_detail_drops_conversation_text() -> None:
    out = json.loads(
        db.clean_detail(
            {
                "notification_type": "permission_prompt",
                "prompt": "secret user text",
                "last_assistant_message": "secret reply",
                "tool_input": {"command": "rm -rf /"},
                "tool_name": "Bash",
            }
        )
    )
    assert out == {"notification_type": "permission_prompt", "tool_name": "Bash"}


def test_concurrent_fresh_init(tmp_path: Path) -> None:
    import threading

    p = tmp_path / "rubban.sqlite"
    errors: list[BaseException] = []

    def go() -> None:
        try:
            db.connect(p).close()
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=go) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_refuses_symlinked_database(tmp_path: Path) -> None:
    from rubban import paths

    target = tmp_path / "elsewhere.sqlite"
    target.write_bytes(b"")
    d = tmp_path / "state"
    d.mkdir(mode=0o700)
    (d / "rubban.sqlite").symlink_to(target)
    with pytest.raises(paths.UnsafeLocationError):
        db.connect(d / "rubban.sqlite")


def test_a_deleted_command_leaves_no_bytes_in_any_file(tmp_path: Path) -> None:
    """Constitution VI (akhiq T090 cycles 5-6): "deleted" means gone from the database file AND
    the write-ahead log, while the service keeps its connection open."""
    from rubban.store import repo

    path = tmp_path / "r.sqlite"
    conn = db.connect(path)
    marker = "PENDING-COMMAND-" + "q" * 64
    conn.execute(
        "INSERT INTO pending_dialog (request_id, launch_id, command, seen_at) VALUES (?, ?, ?, ?)",
        ("r1", "l1", marker, "2026-10-19T00:00:00Z"),
    )
    repo.forget_all_dialogs(conn, "l1")
    conn.execute("INSERT INTO pending_dialog (request_id, launch_id, command, seen_at)"
                 " VALUES ('r2', 'l2', 'other', 'x')")  # fmt: skip
    data = b"".join(p.read_bytes() for p in tmp_path.iterdir() if p.name.startswith("r.sqlite"))
    conn.close()
    assert marker.encode() not in data
