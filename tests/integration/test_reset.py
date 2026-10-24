"""`rub reset` (012 FR-032, FR-032a, FR-034; research R11) against a private tmux server and the
fake claude, in throwaway config/state folders and temporary member folders only."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rubban import paths
from rubban.cli import app
from rubban.launch import tmux
from rubban.messages import msg
from rubban.service import auth
from rubban.service import runner as svc
from rubban.store import db, reset
from tests.integration.test_up_down import SETUP_LINK, wait, write_ws
from tests.safety.test_no_member_writes import snapshot

cli = CliRunner()


@pytest.fixture
def env(
    locs: paths.Locations, fake_claude_bin: Path, tmux_socket: str
) -> Iterator[paths.Locations]:
    yield locs
    cli.invoke(app, ["down", "--all"])
    svc.stop(locs)
    wait(lambda: svc.running_pid(locs) is None, 5)


def _running_project(env: paths.Locations, tmp_path: Path) -> tuple[Path, Path]:
    """Project ``demo`` with a lead in a folder of its own choosing, its lead running, and an
    owner account."""
    lead = tmp_path / "leadhere"
    lead.mkdir()
    (lead / "CLAUDE.md").write_text("lead rules\n")
    root, f = write_ws(tmp_path, extra=f'\n[lead]\nfolder = "{lead}"\n')
    r = cli.invoke(app, ["init", "--from", str(f), "--yes"])
    assert r.exit_code == 0, r.output
    r = cli.invoke(app, ["up", "-w", "demo"])
    assert r.exit_code == 0, r.output
    assert {s.name for s in tmux.owned_sessions("demo")} == {"rub_demo_lead"}
    conn = db.connect(env.database)
    try:
        auth.create_user(conn, "owner", "a long enough password")
    finally:
        conn.close()
    return root, lead


def _count(env: paths.Locations, table: str) -> int:
    conn = db.connect(env.database)
    try:
        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    finally:
        conn.close()


def test_a_session_that_will_not_stop_blocks_the_reset_and_nothing_is_deleted(
    env: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SC-008: a session that does not stop is named, exit 4, and nothing is deleted."""
    _running_project(env, tmp_path)
    with monkeypatch.context() as m:  # tmux "fails" to end it
        m.setattr(tmux, "kill_session", lambda *_a, **_k: False)
        m.setattr(tmux, "kill_owned", lambda *_a, **_k: [])
        r = cli.invoke(app, ["reset"], input=msg("cli:danger.confirm_word") + "\n")
    assert r.exit_code == 4, r.output
    assert msg("cli:danger.reset_blocked", sessions="rub_demo_lead") in r.output
    assert (env.workspaces / "demo.toml").is_file()
    assert _count(env, "board_user") == 1 and _count(env, "conversation") >= 1
    assert not reset.in_progress(env)
    assert tmux.owned_sessions("demo")


def test_a_completed_reset_leaves_first_start_and_folders_unchanged(
    env: paths.Locations, tmp_path: Path
) -> None:
    """SC-008, FR-034: after `rub reset` every session is gone, every row and Rubban's files
    are deleted (rubban.toml kept), the board is stopped, member and lead folders are exactly
    as they were, and the next `rub up` prints a setup link."""
    root, lead = _running_project(env, tmp_path)
    before = snapshot(root, lead)
    r = cli.invoke(app, ["reset"], input="nope\n")
    assert r.exit_code == 4 and _count(env, "board_user") == 1, r.output  # wrong word
    r = cli.invoke(app, ["reset"], input=msg("cli:danger.confirm_word") + "\n")
    assert r.exit_code == 0, r.output
    kept = msg("cli:manage.list_separator").join(reset.KEPT)
    assert msg("cli:danger.reset_done", kept=kept) in r.output
    assert tmux.owned_sessions("demo") == []
    assert svc.running_pid(env) is None
    for table in ("board_user", "conversation", "launch_record", "ticket", "settings_change"):
        assert _count(env, table) == 0, table
    assert not (env.workspaces / "demo.toml").exists()
    assert env.service_config.is_file() and not reset.in_progress(env)
    assert snapshot(root, lead) == before
    r = cli.invoke(app, ["up"])
    assert r.exit_code == 0 and SETUP_LINK.search(r.output), r.output


def test_without_tmux_installed_no_session_can_exist_and_the_reset_completes(
    locs: paths.Locations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No tmux binary: no session can exist, so nothing blocks the reset (never "unknown")."""
    import shutil

    conn = db.connect(locs.database)
    try:
        auth.create_user(conn, "owner", "a long enough password")
        monkeypatch.setattr(shutil, "which", lambda *_a, **_k: None)
        reset.run(conn, locs, by=None)
    finally:
        conn.close()
    assert _count(locs, "board_user") == 0 and not reset.in_progress(locs)
