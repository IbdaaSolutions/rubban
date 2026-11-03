"""`rub up` / `status` / `down` against a private tmux server and the fake claude (US2)."""

from __future__ import annotations

import json
import re
import socket
import subprocess
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from rubban import paths
from rubban.cli import app
from rubban.launch import tmux
from rubban.messages import msg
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


def test_up_starts_only_the_lead(env: paths.Locations, tmp_path: Path, tmux_socket: str) -> None:
    """011 FR-015, SC-002: members start when a conversation calls them, not at `rub up`."""
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    code, out = invoke("up", "-w", "demo")
    assert code == 0, out
    assert {s.name for s in tmux.owned_sessions("demo")} == {"rub_demo_lead"}
    assert msg("cli:up.members_on_demand") in out
    status = json.loads(invoke("status", "--json")[1])
    assert status["lead"]["address"] == "DE-1"  # 011: its address is its conversation's
    code, out = invoke("up", "-w", "demo", "--only", "api")  # one member, in its own conversation
    assert code == 0, out
    assert {s.name for s in tmux.owned_sessions("demo")} == {"rub_demo_lead", "rub_demo_api"}
    invoke("down", "-w", "demo")


def test_up_status_down_cycle(env: paths.Locations, tmp_path: Path, tmux_socket: str) -> None:
    root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    before = snapshot(root)

    code, out = invoke("up", "-w", "demo", "--all-members")
    assert code == 0, out
    names = {s.name for s in tmux.owned_sessions("demo")}
    assert names == {"rub_demo_api", "rub_demo_web", "rub_demo_lead"}
    assert wait(lambda: svc.running_pid(env) is not None)

    # Idempotent: a second up starts nothing new and records nothing twice.
    code, out = invoke("up", "-w", "demo", "--all-members")
    assert code == 0, out
    assert {s.name for s in tmux.owned_sessions("demo")} == names
    assert msg("cli:up.service_running") in out  # says so, instead of saying nothing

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
    code, out = invoke("down", "-w", "demo")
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
    code, out = invoke("up", "-w", "demo", "--all-members")
    assert code == 4, out  # clash with a session Rubban did not start
    assert tmux.find("rub_demo_web") is not None and not tmux.find("rub_demo_web").owned  # type: ignore[union-attr]

    _other_root, f2 = write_ws(tmp_path, "other")
    assert invoke("init", "--from", str(f2))[0] == 0
    code, out = invoke("up", "--all-members", "--workspace", "other")
    assert code == 0, out  # several projects run at once (002, D-26)
    assert tmux.find("rub_other_api") is not None and tmux.find("rub_demo_api") is not None
    invoke("down", "--workspace", "other")
    assert svc.running_pid(env) is not None  # the service stays for the project still running
    invoke("down", "--workspace", "demo")
    assert svc.running_pid(env) is not None  # 012 FR-003: and after the last one too

    subprocess.run(["tmux", "-L", tmux_socket, "kill-session", "-t", "rub_demo_web"], check=True)
    import shutil

    shutil.rmtree(root / "web")
    code, out = invoke("up", "--all-members", "--workspace", "demo")
    assert code == 5, out  # missing path: others still start
    assert tmux.find("rub_demo_api") is not None
    invoke("down", "--workspace", "demo")


def test_signed_out_refuses(
    env: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    monkeypatch.setenv("FAKE_CLAUDE_LOGGED_IN", "0")
    code, out = invoke("up", "-w", "demo", "--all-members")
    assert code == 3, out
    assert tmux.owned_sessions("demo") == []


def test_too_old_claude_refuses(
    env: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    monkeypatch.setenv("FAKE_CLAUDE_VERSION", "2.1.200")
    code, out = invoke("up", "-w", "demo", "--all-members")
    assert code == 3, out


def test_a_running_session_keeps_its_hook_secret(env: paths.Locations, tmp_path: Path) -> None:
    """A second `rub up` must not mint a new secret for a session already running: its hooks
    still carry the old one (the settings file it loaded)."""
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("up", "-w", "demo", "--all-members")[0] == 0
    settings_files = sorted((env.state / "workspaces" / "demo" / "launch").glob("*.settings.json"))
    before = {p.name: p.read_text() for p in settings_files}
    from rubban.store import db, repo

    conn = db.connect(env.database)

    def secrets() -> dict[str, str | None]:
        launches = repo.active_launches(conn, "demo")
        return {lch.name: lch.hook_token_hash for lch in launches if lch.kind != "aux_window"}

    hashes = secrets()
    assert invoke("up", "-w", "demo", "--all-members")[0] == 0
    assert {p.name: p.read_text() for p in settings_files} == before  # lead and members
    assert secrets() == hashes and set(hashes) == {"api", "web", "lead"} and all(hashes.values())
    conn.close()


# --- 002 US3: several projects at once (T053) ---------------------------------------------------


def projects(*args: str) -> dict[str, dict[str, object]]:
    code, out = invoke(*args, "--json")
    assert code == 0, out
    return {str(p["project"]): p for p in json.loads(out)["projects"]}


def _ageless(value: object) -> object:
    """``value`` without ``age_seconds`` (005 summaries), which moves between two calls."""
    if isinstance(value, dict):
        return {k: _ageless(v) for k, v in value.items() if k != "age_seconds"}  # pyright: ignore[reportUnknownVariableType]
    if isinstance(value, list):
        return [_ageless(v) for v in value]  # pyright: ignore[reportUnknownVariableType]
    return value


def test_status_all_project_list_and_down_all(env: paths.Locations, tmp_path: Path) -> None:
    _root, f = write_ws(tmp_path)
    _other, f2 = write_ws(tmp_path, "other")
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("init", "--from", str(f2))[0] == 0
    assert invoke("project", "list", "--json")[0] == 0
    assert {p["state"] for p in projects("project", "list").values()} == {"stopped"}

    assert invoke("up", "--all-members", "-w", "demo")[0] == 0
    assert invoke("up", "-w", "other", "--only", "api")[0] == 0
    seen = projects("status", "--all")
    assert seen["demo"]["state"] == "running" and seen["other"]["state"] == "partly"
    assert (seen["demo"]["running_sessions"], seen["demo"]["expected_sessions"]) == (3, 3)
    assert (seen["other"]["running_sessions"], seen["other"]["expected_sessions"]) == (1, 3)
    assert all(isinstance(p["needs_you"], int) for p in seen.values())
    code, out = invoke("status", "--all", "--json")
    assert json.loads(out)["service"] == "running"
    # One computation for both. A session's SessionStart hook arrives on its own time and may land
    # between two reads, so the two commands are compared until the state has settled.
    assert wait(
        lambda: _ageless(projects("project", "list")) == _ageless(projects("status", "--all"))
    )
    code, out = invoke("project", "list")
    assert code == 0 and "demo" in out and "other" in out and "3/3" in out and "1/3" in out
    assert invoke("status", "--all", "-w", "demo")[0] == 2
    assert invoke("down", "--all", "-w", "demo")[0] == 2

    code, out = invoke("down", "--all")
    assert code == 0, out
    assert tmux.owned_sessions("demo") == [] and tmux.owned_sessions("other") == []
    assert {p["state"] for p in projects("project", "list").values()} == {"stopped"}
    assert wait(lambda: svc.running_pid(env) is None)  # the service stops with the last one
    code, out = invoke("down", "--all")
    assert code == 0, out  # nothing running: says so


def test_up_resume_last_resumes_what_can_be_resumed(
    env: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rubban.launch import resumable
    from rubban.store import db, repo

    home = tmp_path / "claude-home"
    (home / "projects").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("up", "-w", "demo", "--all-members")[0] == 0
    assert invoke("down", "-w", "demo")[0] == 0
    conn = db.connect(env.database)
    api = repo.latest_conversation(conn, "demo", "api")
    c = repo.get_conversation(conn, api or "")
    assert c is not None and c.folder and c.claude_session_id and c.state == "stopped"
    kept = resumable.transcript_path(Path(c.folder), c.claude_session_id, home)
    assert wait(kept.exists)  # the fake claude keeps a transcript like the real one
    for t in (home / "projects").rglob("*.jsonl"):
        if t != kept:
            t.unlink()  # only api's conversation is still kept by Claude Code

    code, out = invoke("up", "-w", "demo", "--all-members", "--resume-last")
    assert code == 0, out
    lines = out.splitlines()
    assert any("resumed" in ln and "api" in ln for ln in lines), out
    for name in ("web", "lead"):
        assert any(name in ln and "none could be resumed" in ln for ln in lines), out
    assert repo.latest_conversation(conn, "demo", "api") == c.id
    kinds = [e.kind for e in repo.lifecycle_events(conn, c.id)]
    assert kinds[-1] == "resumed"
    assert conn.execute(
        "SELECT COUNT(*) FROM conversation WHERE workspace = 'demo' AND member = 'api'"
    ).fetchone()[0] == 1  # fmt: skip
    conn.close()
    invoke("down", "-w", "demo")


def test_down_stops_a_project_whose_definition_is_gone(
    env: paths.Locations, tmp_path: Path
) -> None:
    from rubban.launch import lock
    from rubban.store import db, repo

    _root, f = write_ws(tmp_path)
    _other, f2 = write_ws(tmp_path, "other")
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("init", "--from", str(f2))[0] == 0
    assert invoke("up", "--all-members", "-w", "demo")[0] == 0
    assert invoke("up", "--all-members", "-w", "other")[0] == 0

    # A definition that broke while running: `down -w` stops it by name, and says why.
    (env.workspaces / "other.toml").write_text("not = [valid")
    code, out = invoke("down", "-w", "other")
    assert code == 0, out
    assert "other" in out and tmux.owned_sessions("other") == []
    assert lock.running(env) == ["demo"]
    assert svc.running_pid(env) is not None  # demo still runs

    # A definition that was removed: `down --all` stops it too, and the service with it.
    assert invoke("up", "--all-members", "-w", "demo")[0] == 0
    (env.workspaces / "demo.toml").unlink()
    code, out = invoke("down", "--all")
    assert code == 0, out
    assert "demo" in out and tmux.owned_sessions("demo") == []
    assert lock.running(env) == []
    conn = db.connect(env.database)
    assert repo.active_launches(conn, "demo") == []
    rows = conn.execute("SELECT state FROM conversation WHERE workspace = 'demo'").fetchall()
    assert rows and {r["state"] for r in rows} == {"stopped"}
    conn.close()
    assert wait(lambda: svc.running_pid(env) is None)


def test_up_names_the_conversation_holding_a_shared_folder(
    env: paths.Locations, tmp_path: Path
) -> None:
    """contracts/cli.md exit 4: the folder is held by another running conversation, here one
    of another project sharing the member folder; the output names it and its project."""
    from rubban.store import db, repo

    root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    other = tmp_path / "other.toml"
    (tmp_path / "other-root").mkdir()
    other.write_text(
        f'schema = 1\nname = "other"\nroot = "{tmp_path / "other-root"}"\n\n'
        f"[tickets]\nfolder_limit = 1\n\n"  # 011: at its limit, a shared folder is held
        f'[[members]]\nname = "shared"\npath = "{root / "api"}"\n'
    )
    assert invoke("init", "--from", str(other))[0] == 0
    assert invoke("up", "--all-members", "-w", "demo", "--no-lead")[0] == 0
    conn = db.connect(env.database)
    holder = repo.latest_conversation(conn, "demo", "api")
    conn.close()
    assert holder
    code, out = invoke("up", "--all-members", "-w", "other", "--no-lead")
    assert code == 4, out
    line = next(ln for ln in out.splitlines() if "shared" in ln)
    assert holder[:8] in line and "demo" in line
    invoke("down", "--all")


def test_project_set_validates_and_saves(env: paths.Locations, tmp_path: Path) -> None:
    from rubban.config import models as cfg

    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("project", "set")[0] == 2  # nothing to set
    saved = env.workspaces / "demo.toml"
    before = saved.read_text()
    for args in (("--max-age-days", "0"), ("--max-age-days", "3651"),
                 ("--max-messages", "49"), ("--max-messages", "20001"),
                 ("--board-start", "maybe")):  # fmt: skip
        code, out = invoke("project", "set", *args)
        assert code == 2, (args, out)
    assert saved.read_text() == before  # a refused change writes nothing
    code, out = invoke("project", "set", "--max-age-days", "30", "--max-messages", "50",
                       "--board-start", "off")  # fmt: skip
    assert code == 0, out
    assert saved.read_text() != before
    ws = cfg.load_workspace(saved)
    assert (ws.history.max_age_days, ws.history.max_messages) == (30, 50)
    assert ws.board.start_conversations is False
    assert invoke("project", "set", "--board-start", "on")[0] == 0
    ws = cfg.load_workspace(saved)
    assert ws.board.start_conversations is True and ws.history.max_age_days == 30


def test_project_set_waits_for_the_config_lock_and_keeps_other_changes(
    env: paths.Locations, tmp_path: Path
) -> None:
    """A change made while another writer holds the lock is read afresh, never lost."""
    import threading

    from rubban.config import models as cfg
    from rubban.launch import lock

    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    saved = env.workspaces / "demo.toml"
    result: list[int] = []
    with lock.config(env, "demo"):
        t = threading.Thread(
            target=lambda: result.append(invoke("project", "set", "--max-messages", "60")[0])
        )
        t.start()
        time.sleep(0.3)
        assert result == []  # waiting for the lock
        ws = cfg.load_workspace(saved)  # the other writer's change, saved under the lock
        cfg.save_workspace(
            env, ws.model_copy(update={"board": cfg.BoardCfg(start_conversations=False)})
        )
    t.join(10)
    assert result == [0]
    ws = cfg.load_workspace(saved)
    assert ws.history.max_messages == 60 and ws.board.start_conversations is False


def show_config() -> dict[str, dict[str, Any]]:
    """``status --show-config --json``: each running session by name, the lead as "lead"."""
    code, out = invoke("status", "--show-config", "--json")
    assert code == 0, out
    shown = json.loads(out)
    rows = {s["name"]: s for s in shown["sessions"]}
    return rows | ({"lead": shown["lead"]} if shown.get("lead") else {})


def _written_rc(session: dict[str, Any]) -> bool:
    """``remoteControlAtStartup`` in the settings file this launch was actually given."""
    return json.loads(Path(session["settings"]).read_text())["remoteControlAtStartup"]


def _rc_args(session: dict[str, Any]) -> list[str]:
    return [a for a in session["argv"] if a.startswith("--remote-control")]


def test_status_shows_each_members_brief_choice(env: paths.Locations, tmp_path: Path) -> None:
    """US6 scenario 5 (FR-051): `--show-config` lists the brief choice beside the inheritance
    choices, with the revision each session was given."""
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("member", "set", "api", "--brief", "on")[0] == 0
    r = cli.invoke(app, ["brief", "edit", "--from", "-"], input="# Brief")
    assert r.exit_code == 0, r.output
    assert invoke("up", "-w", "demo", "--all-members", "--no-lead")[0] == 0
    rows = show_config()
    assert (rows["api"]["brief"], rows["api"]["brief_revision"]) == (True, 1)
    assert (rows["web"]["brief"], rows["web"]["brief_revision"]) == (False, None)
    assert (rows["api"]["worktrees"], rows["web"]["worktrees"]) == (False, False)  # FR-070
    code, out = invoke("status", "--show-config")
    assert code == 0, out
    assert "brief: on (this session got revision 1)" in out
    assert "brief: off (this session got revision -)" in out
    assert "separate copies: off" in out
    assert out.count("    status line: ") == 2  # one per session, never the owner's command
    invoke("down", "-w", "demo")


def test_remote_control_is_chosen_per_project_member_and_launch(
    env: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-27: off by default; `project set`, `member set` and a one-off launch title decide which
    sessions start with Claude Code's Remote Control, `--show-config` says why, and every
    launch's own settings file says remoteControlAtStartup exactly as its argv chose. The CLI's
    argument refusals are in tests/unit/test_cli_conv.py."""
    from rubban.config import models as cfg
    from rubban.store import db, repo

    home = tmp_path / "claude-home"
    (home / "projects").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    saved = env.workspaces / "demo.toml"
    before = saved.read_text()
    for args in (("project", "set", "--remote-control", "maybe"),
                 ("project", "set", "--lead-remote-control", "yes"),
                 ("member", "set", "api", "--remote-control", "sometimes")):  # fmt: skip
        assert invoke(*args)[0] == 2, args
    assert saved.read_text() == before  # a refused change writes nothing
    assert invoke("project", "set", "--remote-control", "on")[0] == 0
    code, out = invoke("member", "set", "web", "--remote-control", "off")
    assert code == 0 and msg("cli:remote_control.new_sessions_only") in out, out
    assert invoke("project", "set", "--lead-remote-control", "off")[0] == 0
    ws = cfg.load_workspace(saved)
    assert ws.remote_control is True and ws.member("web").remote_control is False  # type: ignore[union-attr]
    assert ws.lead.remote_control is False
    assert invoke("up", "-w", "demo", "--all-members", "--no-lead")[0] == 0
    rows = show_config()
    # 011: the session title defaults to its name, the thread's address (research R4)
    assert re.fullmatch(r"--remote-control=DE-\d+", " ".join(_rc_args(rows["api"])))
    assert _rc_args(rows["web"]) == []  # the member's own "off" beats the project's "on"
    assert (rows["api"]["remote_control_source"], rows["web"]["remote_control_source"]) == (
        "project", "member",
    )  # fmt: skip
    # What each started with (its argv): whether it is on now is the board's, from its hooks,
    # which `rub status` never sees (002 research F-rc).
    assert rows["api"]["remote_control_reading"] == rows["web"]["remote_control_reading"] == "argv"
    assert (rows["api"]["remote_control"], rows["web"]["remote_control"]) == (True, False)
    assert rows["api"]["remote_control_name"].startswith("DE-")
    assert not rows["web"]["remote_control_name"]
    code, out = invoke("status", "--show-config")
    assert msg("cli:status.remote_control.project",
               state=msg("cli:status.rc_started_on_named", name=rows["api"]["remote_control_name"]),
               next=msg("cli:status.on")) in out  # fmt: skip
    assert out.count(msg("cli:status.rc_live")) == 2  # one per running session
    # A one-off title turns it on for this launch only, though the lead's own setting is off.
    code, out = invoke("conv", "new", "--lead", "--remote-control-name", " Reel review ")
    assert code == 0, out
    rows = show_config()
    assert _rc_args(rows["lead"]) == ["--remote-control=Reel review"]
    names = [a for a in rows["lead"]["argv"] if a.startswith("--name=")]  # 011: its address
    assert re.fullmatch(r"--name=DE-\d+", names[0]) and rows["lead"]["remote_control_next"] is False
    for s in rows.values():
        assert _written_rc(s) is bool(_rc_args(s)), s["name"]

    assert invoke("down", "-w", "demo")[0] == 0
    conn = db.connect(env.database)
    web = repo.latest_conversation(conn, "demo", "web") or ""
    conn.close()
    assert web
    # The member is off, but this one resume is titled: argv and settings file both say on.
    code, out = invoke("conv", "resume", web, "--yes", "--remote-control-name", " Night shift ")
    assert code == 0, out
    resumed = show_config()["web"]
    assert _rc_args(resumed) == ["--remote-control=Night shift"] and _written_rc(resumed) is True
    assert invoke("conv", "stop", web, "--yes")[0] == 0
    code, out = invoke("conv", "branch", web, "--remote-control-name", "Fork")
    assert code == 0, out
    branched = show_config()["web"]
    assert _rc_args(branched) == ["--remote-control=Fork"] and _written_rc(branched) is True
    assert branched["settings"] != resumed["settings"]  # each launch its own file
    assert invoke("member", "set", "web", "--remote-control", "project")[0] == 0
    assert cfg.load_workspace(saved).member("web").remote_control is None  # type: ignore[union-attr]
    invoke("down", "-w", "demo")


def test_cli_reads_never_sweep_retention(  # akhiq review W5
    env: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rubban.service import reconcile

    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    swept: list[str] = []
    monkeypatch.setattr(reconcile, "sweep_retention", lambda *a: swept.append("swept") or 0)
    assert invoke("project", "list")[0] == 0
    assert invoke("status")[0] == 0
    assert invoke("status", "--all")[0] == 0
    assert swept == []


# --- 012 US1: the board without a project (T010, T011) -------------------------------------------


def board_answers(locs: paths.Locations) -> bool:
    """The board's listener answers HTTP (any status: every route but sign-in needs sign-in)."""
    import http.client

    from rubban.config import models as cfg

    port = cfg.load_service(locs.service_config).listen.port
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.request("GET", "/api/v1/me")
        return conn.getresponse().status > 0
    except OSError:
        return False
    finally:
        conn.close()


def board_line(locs: paths.Locations) -> str:
    from rubban.config import models as cfg

    return msg("cli:up.board_at", url=svc.board_url(cfg.load_service(locs.service_config).listen))


# 012 FR-007: the setup link line of contracts/cli.md (the secret: 32 bytes, URL-safe base64).
SETUP_LINK = re.compile(r"^  (http://127\.0\.0\.1:\d+)/-/setup#([A-Za-z0-9_-]{43})$", re.M)


def test_service_starts_with_no_project_and_no_workspace_file(env: paths.Locations) -> None:
    """FR-002 (T010): the service needs no project, nor even a workspace folder."""
    assert not env.workspaces.exists()
    pid = svc.start_detached(env)
    assert pid is not None and svc.running_pid(env) == pid
    command = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "command="],
                             capture_output=True, text=True, check=True).stdout  # fmt: skip
    assert "rubban.service" in command and "--workspace" not in command
    assert board_answers(env)
    assert svc.stop(env)


def test_board_url_without_a_record_prefers_a_configured_loopback_address() -> None:
    """The fallback when no running service has recorded what it bound: a loopback entry of
    the configured list (always bound when it can be), else the first; brackets for IPv6."""
    from rubban.config import models as cfg

    assert svc.board_url(cfg.Listen(port=9001)) == "http://127.0.0.1:9001/"
    assert svc.board_url(cfg.Listen(host=cfg.PRIVATE, port=9001)) == "http://127.0.0.1:9001/"
    assert svc.board_url(cfg.Listen(host=("::1", "127.0.0.1"), port=9001)) == "http://[::1]:9001/"
    assert (
        svc.board_url(cfg.Listen(host=("192.0.2.1", "127.0.0.1"), port=9001))
        == "http://127.0.0.1:9001/"
    )
    assert (
        svc.board_url(cfg.Listen(host=("198.51.100.7",), port=9001)) == "http://198.51.100.7:9001/"
    )


def _held(family: socket.AddressFamily, host: str, port: int) -> socket.socket:
    s = socket.socket(family, socket.SOCK_STREAM)
    if family == socket.AF_INET6:
        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
    s.bind((host, port))
    s.listen()
    return s


def test_up_prints_an_address_the_board_really_listens_on(env: paths.Locations) -> None:
    """W4: the first configured address cannot be bound (not this machine's) and the next,
    the IPv6 loopback, is held by another program: the board listens on 127.0.0.1 only, and
    that is the address `rub up` and `rub down` print, from what the service recorded."""
    from rubban.config import models as cfg

    port = cfg.load_service(env.service_config).listen.port
    with socket.socket() as probe, pytest.raises(OSError):
        probe.bind(("192.0.2.1", port))  # precondition: not an address of this machine
    paths.write_private_file(
        env.service_config,
        f'[listen]\nhost = ["192.0.2.1", "::1", "127.0.0.1"]\nport = {port}\n'.encode(),
    )
    with _held(socket.AF_INET6, "::1", port):
        code, out = invoke("up")
        assert code == 0, out
        real = f"http://127.0.0.1:{port}/"
        assert msg("cli:up.board_at", url=real) in out, out
        assert "192.0.2.1" not in out and "[::1]" not in out
        assert board_answers(env)
        code, out = invoke("down")
        assert code == 0 and msg("cli:down.board_running", url=real) in out, out
        assert invoke("down", "--board")[0] == 0
    assert not svc.addresses_file(env).exists()  # removed with the pidfile


def test_serve_runs_the_board_in_the_foreground(env: paths.Locations) -> None:
    """W3: `rub serve` alone runs the board in this process; its address is printed once the
    board listens, and it stops on SIGTERM."""
    import os
    import sys

    proc = subprocess.Popen(
        [sys.executable, "-P", "-m", "rubban.cli", "serve"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=os.environ.copy(),
    )  # fmt: skip
    try:
        assert wait(lambda: board_answers(env), 15), "the board never answered"
        assert svc.running_pid(env) == proc.pid
    finally:
        proc.terminate()
        out, _ = proc.communicate(timeout=15)
    assert proc.returncode == 0, out
    assert board_line(env) in out, out
    assert msg("cli:up.no_project_started") in out and SETUP_LINK.search(out), out
    assert svc.running_pid(env) is None


def test_serve_refuses_when_the_board_cannot_start(env: paths.Locations) -> None:
    """W3, I4: a running board is named with its address (and nothing about projects); a
    service still starting (its lock held, no pidfile yet) or a held port is exit 4 with a
    catalogue line, and no address is printed for a board that does not listen."""
    import fcntl
    import os

    from rubban.config import models as cfg

    port = cfg.load_service(env.service_config).listen.port
    url = f"http://127.0.0.1:{port}/"
    with _held(socket.AF_INET, "127.0.0.1", port):
        code, out = invoke("serve")
        assert code == 4, out
        assert msg("cli:serve.cannot_listen", port=port, config=str(env.service_config)) in out
        assert url not in out
    fd = os.open(env.state / "service.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # as a service that is starting
        code, out = invoke("serve")
        assert code == 4 and msg("cli:serve.already_running") in out, out
        assert url not in out
    finally:
        os.close(fd)
    assert svc.start_detached(env) is not None
    code, out = invoke("serve")
    assert code == 0, out
    assert msg("cli:serve.already_running") in out and msg("cli:up.board_at", url=url) in out
    assert msg("cli:up.no_project_started") not in out


def test_up_prints_a_setup_link_until_an_owner_exists(env: paths.Locations) -> None:
    """012 FR-007 (T014; was W1): with no owner, `rub up` prints a one-time setup link (the
    board's address, /-/setup, the secret as fragment) and still names `rub user add`. Each
    `rub up` replaces the link; the secret is kept only as its hash and never reaches the
    service's log; once an owner exists, no link and no account line."""
    from rubban.service import auth, setup
    from rubban.store import db

    code, out = invoke("up")
    assert code == 0, out
    found = SETUP_LINK.search(out)
    assert found is not None, out
    first = found[2]
    assert "rub user add <name>" in out
    assert msg("cli:up.setup_link", link=f"{found[1]}/-/setup#{first}") in out
    assert msg("cli:up.no_account") not in out
    assert board_line(env).removeprefix(msg("cli:up.board_at", url="")) == found[1] + "/"
    code, out = invoke("up")
    found = SETUP_LINK.search(out)
    assert code == 0 and found is not None and found[2] != first, out
    conn = db.connect(env.database)
    try:
        assert not setup.valid(conn, first) and setup.valid(conn, found[2])  # replaced
        raw = conn.execute("SELECT token_hash FROM setup_token").fetchall()
        assert len(raw) == 1 and found[2].encode() not in bytes(raw[0][0])
        auth.create_user(conn, "owner", "a long enough password")
    finally:
        conn.close()
    for f in env.state.rglob("*"):
        if f.is_file():
            data = f.read_bytes()
            assert first.encode() not in data and found[2].encode() not in data, f
    code, out = invoke("up")
    assert code == 0 and SETUP_LINK.search(out) is None, out
    assert msg("cli:up.no_account") not in out


def test_up_names_rub_user_add_when_no_address_can_be_named(
    env: paths.Locations, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No board address to put in a link: no secret is issued, `rub user add` is named."""
    from rubban.cli import session
    from rubban.store import db

    paths.ensure_private_dir(env.state)
    db.connect(env.database).close()
    monkeypatch.setattr(svc, "service_url", lambda _locs: None)
    session._say_started_board(env)  # pyright: ignore[reportPrivateUsage]
    out = capsys.readouterr().out
    assert msg("cli:up.no_account") in out and "/-/setup" not in out
    conn = db.connect(env.database)
    try:
        assert conn.execute("SELECT COUNT(*) FROM setup_token").fetchone()[0] == 0
    finally:
        conn.close()


def test_up_with_a_project_on_a_fresh_host_prints_the_setup_link(
    env: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """012 FR-007 (review W4): `rub up -w <project>` with no account yet prints the setup link
    once the service is up, as `rub up` alone does; with no address to name, `rub user add`."""
    from rubban.store import db

    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    code, out = invoke("up", "-w", "demo")
    assert code == 0, out
    found = SETUP_LINK.search(out)
    assert found is not None, out
    assert msg("cli:up.setup_link", link=f"{found[1]}/-/setup#{found[2]}") in out
    assert msg("cli:up.no_account") not in out
    assert out.index(msg("cli:up.service_started")) < found.start()  # once the board is up
    monkeypatch.setattr(svc, "service_url", lambda _locs: None)
    code, out = invoke("up", "-w", "demo")
    assert code == 0, out
    assert msg("cli:up.no_account") in out and "/-/setup" not in out, out
    conn = db.connect(env.database)
    try:  # the first link still stands: nothing was issued without an address
        assert conn.execute("SELECT COUNT(*) FROM setup_token").fetchone()[0] == 1
    finally:
        conn.close()
    invoke("down", "-w", "demo")


def test_workspace_option_help_no_longer_says_it_is_picked_for_up_serve_down() -> None:
    """W2: -w names the project; up, serve and down never pick one without it, so its help
    must not say it is needed only when several projects exist."""
    from rubban.cli import common

    text = msg("cli:help.option_workspace")
    assert common.WORKSPACE_OPTION.help == text
    assert "more than one" not in text
    assert all(name in text for name in ("up", "serve", "down"))


def test_down_list_and_board_create_no_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I3: `rub down` alone and `rub down --board` only read: on a host where Rubban never ran,
    they say nothing runs and create none of Rubban's folders."""
    fresh = paths.Locations(
        config=tmp_path / "fresh-config", state=tmp_path / "fresh-state",
        runtime=tmp_path / "fresh-run",
    )  # fmt: skip
    monkeypatch.setenv("RUBBAN_CONFIG_DIR", str(fresh.config))
    monkeypatch.setenv("RUBBAN_STATE_DIR", str(fresh.state))
    monkeypatch.setenv("RUBBAN_RUNTIME_DIR", str(fresh.runtime))
    code, out = invoke("down")
    assert code == 0 and msg("cli:down.board_not_running") in out, out
    code, out = invoke("down", "--board")
    assert code == 0 and msg("cli:down.board_not_running") in out, out
    assert not any(p.exists() for p in (fresh.config, fresh.state, fresh.runtime))


def test_up_alone_starts_the_board_and_nothing_else(
    env: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-001, SC-007: `rub up` with no project starts the board, prints its address, checks no
    tool, and never picks a project, even the only one: no lead or agent process exists."""
    from rubban import versioncheck
    from rubban.launch import lock
    from rubban.store import db, repo

    def no_tool_check(*_a: object) -> object:
        raise AssertionError("rub up without a project checked a tool")

    code, out = invoke("up")  # no project at all, not even the folder for them
    assert code == 0, out
    assert board_line(env) in out and msg("cli:up.no_project_started") in out
    assert board_answers(env)
    assert invoke("down", "--board")[0] == 0 and svc.running_pid(env) is None

    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0  # exactly one project exists
    with monkeypatch.context() as m:  # undone on the way out, also when the test fails
        m.setattr(versioncheck, "check_tool", no_tool_check)
        m.setattr(versioncheck, "check_sign_in", no_tool_check)
        m.setenv("PATH", "/nonexistent")  # and no claude or tmux to be found either
        code, out = invoke("up")
        assert code == 0, out
        assert board_line(env) in out
        assert wait(lambda: board_answers(env))
    assert invoke("down", "--board")[0] == 0
    code, out = invoke("up")  # claude and tmux at hand now: still the board alone
    assert code == 0 and board_line(env) in out, out
    code, out = invoke("up")  # again: left as it was
    assert code == 0 and msg("cli:up.service_running") in out, out
    for args in (("--all-members",), ("--only", "api"), ("--no-lead",), ("--resume-last",)):
        code, out = invoke("up", *args)  # they start a project: it must be named
        assert code == 2 and msg("cli:up.needs_workspace") in out, (args, out)
    assert tmux.list_sessions() == []  # no lead, no agent, nothing in tmux at all
    assert not (tmp_path / "argv.jsonl").exists()  # the fake claude never ran
    assert lock.running(env) == []
    conn = db.connect(env.database)
    assert repo.active_launches(conn, "demo") == []
    conn.close()


def test_down_forms_stop_only_what_they_name(
    env: paths.Locations, tmp_path: Path, tmux_socket: str
) -> None:
    """FR-003, SC-007: `rub down` alone stops nothing; `-w` stops the project and the board
    stays, also for the last one; `--board` stops the board and agents keep running
    (Principle VI); `--all` stops every project and the board unless `--keep-service`."""
    from rubban.launch import lock

    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("up", "-w", "demo")[0] == 0
    sessions = {s.name for s in tmux.owned_sessions("demo")}
    assert sessions == {"rub_demo_lead"} and svc.running_pid(env) is not None

    code, out = invoke("down")  # nothing named: what runs, and nothing stopped
    assert code == 0, out
    assert msg("cli:down.running", names="demo") in out
    assert msg("cli:down.nothing_stopped") in out and "rub_demo" not in out
    assert {s.name for s in tmux.owned_sessions("demo")} == sessions
    assert svc.running_pid(env) is not None

    for args in (("-w", "demo"), ("--all",), ("--keep-service",)):
        code, out = invoke("down", "--board", *args)
        assert code == 2 and msg("cli:down.board_alone") in out, (args, out)
    for args in (("-w", "demo", "--keep-service"), ("--keep-service",)):  # W5: -w keeps it anyway
        code, out = invoke("down", *args)
        assert code == 2 and msg("cli:down.keep_service_needs_all") in out, (args, out)
    assert {s.name for s in tmux.owned_sessions("demo")} == sessions

    code, out = invoke("down", "--board")  # the board alone
    assert code == 0, out
    assert msg("cli:down.service_stopped") in out and msg("cli:down.agents_kept") in out
    assert svc.running_pid(env) is None
    assert {s.name for s in tmux.owned_sessions("demo")} == sessions  # agents keep running
    assert lock.running(env) == ["demo"]
    code, out = invoke("down", "--board")
    assert code == 0 and msg("cli:down.board_not_running") in out, out

    assert invoke("up")[0] == 0  # the board again, for the project still running
    code, out = invoke("down", "-w", "demo")  # the last project running
    assert code == 0, out
    assert tmux.owned_sessions("demo") == [] and lock.running(env) == []
    assert msg("cli:down.board_kept") in out
    assert svc.running_pid(env) is not None and board_answers(env)  # the board is still up
    code, out = invoke("down")
    assert code == 0 and msg("cli:down.nothing_running") in out, out
    assert svc.running_pid(env) is not None

    assert invoke("up", "-w", "demo")[0] == 0
    code, out = invoke("down", "--all", "--keep-service")
    assert code == 0, out
    assert tmux.owned_sessions("demo") == [] and svc.running_pid(env) is not None
    code, out = invoke("down", "--all")  # no project left: the board stops
    assert code == 0, out
    assert wait(lambda: svc.running_pid(env) is None)
