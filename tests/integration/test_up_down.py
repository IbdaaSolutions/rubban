"""`rub up` / `status` / `down` against a private tmux server and the fake claude (US2)."""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rubban import paths
from rubban.cli import app
from rubban.launch import tmux
from rubban.service import runner as svc
from tests.safety.test_no_member_writes import snapshot

cli = CliRunner()


def wait(pred: Callable[[], bool], timeout: float = 8.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.1)
    return False


def write_ws(tmp_path: Path, name: str = "demo", extra: str = "") -> tuple[Path, Path]:
    root = tmp_path / f"{name}-root"
    for m in ("api", "web"):
        (root / m / ".git").mkdir(parents=True)
        (root / m / "CLAUDE.md").write_text(f"{m} rules\n")
    (root / "CLAUDE.md").write_text("root rules\n")
    f = tmp_path / f"{name}.toml"
    f.write_text(
        f'schema = 1\nname = "{name}"\nroot = "{root}"\n\n'
        f'[[members]]\nname = "api"\npath = "{root / "api"}"\n'
        '  [[members.start_commands]]\n  name = "dev"\n  command = "exit 3"\n\n'
        f'[[members]]\nname = "web"\npath = "{root / "web"}"\n{extra}'
    )
    return root, f


@pytest.fixture
def env(
    locs: paths.Locations, fake_claude_bin: Path, tmux_socket: str
) -> Iterator[paths.Locations]:
    yield locs
    svc.stop(locs)
    wait(lambda: svc.running_pid(locs) is None, 5)


def invoke(*args: str) -> tuple[int, str]:
    r = cli.invoke(app, list(args))
    return r.exit_code, r.output


def test_up_status_down_cycle(env: paths.Locations, tmp_path: Path, tmux_socket: str) -> None:
    root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    before = snapshot(root)

    code, out = invoke("up")
    assert code == 0, out
    names = {s.name for s in tmux.owned_sessions("demo")}
    assert names == {"rub_demo_api", "rub_demo_web", "rub_demo_lead"}
    assert wait(lambda: svc.running_pid(env) is not None)

    # Idempotent: a second up starts nothing new and records nothing twice.
    code, out = invoke("up")
    assert code == 0, out
    assert {s.name for s in tmux.owned_sessions("demo")} == names

    # The fake claude fired SessionStart through rub-hook: the card becomes Idle (no turn yet).
    def lanes() -> dict[str, str]:
        _c, o = invoke("status", "--json")
        return {s["name"]: s["lane"] for s in json.loads(o)["sessions"]}

    assert wait(lambda: lanes() == {"api": "idle", "web": "idle"}), lanes()  # members only
    data = json.loads(invoke("status", "--json")[1])
    api = next(s for s in data["sessions"] if s["name"] == "api")
    assert api["source"] and api["age_seconds"] is not None  # every state has source and age
    assert data["lead"]["state"] == "running"

    # The side window that exits 3 is observed with its exit code, not hidden (FR-011).
    def windows() -> list[dict[str, object]]:
        return [
            w for s in json.loads(invoke("status", "--json")[1])["sessions"] for w in s["windows"]
        ]

    assert wait(lambda: windows() == [{"name": "dev", "state": "exited", "exit_code": 3}]), (
        windows()
    )

    # An unrelated tmux session survives `down`.
    subprocess.run(
        ["tmux", "-L", tmux_socket, "new-session", "-d", "-s", "mine", "sleep 60"], check=True
    )
    code, out = invoke("down")
    assert code == 0, out
    assert tmux.owned_sessions("demo") == []
    assert tmux.find("mine") is not None
    assert snapshot(root) == before  # SC-003: nothing written into members or the root


def test_clash_missing_path_and_second_workspace(
    env: paths.Locations, tmp_path: Path, tmux_socket: str
) -> None:
    root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    subprocess.run(
        ["tmux", "-L", tmux_socket, "new-session", "-d", "-s", "rub_demo_web", "sleep 60"],
        check=True,
    )
    code, out = invoke("up")
    assert code == 4, out  # clash with a session Rubban did not start
    assert tmux.find("rub_demo_web") is not None and not tmux.find("rub_demo_web").owned  # type: ignore[union-attr]

    _other_root, f2 = write_ws(tmp_path, "other")
    assert invoke("init", "--from", str(f2))[0] == 0
    code, out = invoke("up", "--workspace", "other")
    assert code == 4, out  # one workspace at a time
    invoke("down", "--workspace", "demo")

    subprocess.run(["tmux", "-L", tmux_socket, "kill-session", "-t", "rub_demo_web"], check=True)
    import shutil

    shutil.rmtree(root / "web")
    code, out = invoke("up", "--workspace", "demo")
    assert code == 5, out  # missing path: others still start
    assert tmux.find("rub_demo_api") is not None
    invoke("down", "--workspace", "demo")


def test_signed_out_refuses(
    env: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    monkeypatch.setenv("FAKE_CLAUDE_LOGGED_IN", "0")
    code, out = invoke("up")
    assert code == 3, out
    assert tmux.owned_sessions("demo") == []


def test_too_old_claude_refuses(
    env: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    monkeypatch.setenv("FAKE_CLAUDE_VERSION", "2.1.200")
    code, out = invoke("up")
    assert code == 3, out


def test_a_running_session_keeps_its_hook_secret(env: paths.Locations, tmp_path: Path) -> None:
    """A second `rub up` must not mint a new secret for a session already running: its hooks
    still carry the old one (the settings file it loaded)."""
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("up")[0] == 0
    settings_files = sorted((env.state / "workspaces" / "demo" / "launch").glob("*.settings.json"))
    before = {p.name: p.read_text() for p in settings_files}
    from rubban.store import db, repo

    conn = db.connect(env.database)

    def secrets() -> dict[str, str | None]:
        launches = repo.active_launches(conn, "demo")
        return {lch.name: lch.hook_token_hash for lch in launches if lch.kind != "aux_window"}

    hashes = secrets()
    assert invoke("up")[0] == 0
    assert {p.name: p.read_text() for p in settings_files} == before  # lead and members
    assert secrets() == hashes and set(hashes) == {"api", "web", "lead"} and all(hashes.values())
    conn.close()
