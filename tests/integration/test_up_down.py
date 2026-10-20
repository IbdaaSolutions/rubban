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
    assert code == 0, out  # several projects run at once (002, D-26)
    assert tmux.find("rub_other_api") is not None and tmux.find("rub_demo_api") is not None
    invoke("down", "--workspace", "other")
    assert svc.running_pid(env) is not None  # the service stays for the project still running
    invoke("down", "--workspace", "demo")
    assert wait(lambda: svc.running_pid(env) is None)  # and stops with the last one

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


# --- 002 US3: several projects at once (T053) ---------------------------------------------------


def projects(*args: str) -> dict[str, dict[str, object]]:
    code, out = invoke(*args, "--json")
    assert code == 0, out
    return {str(p["project"]): p for p in json.loads(out)["projects"]}


def test_status_all_project_list_and_down_all(env: paths.Locations, tmp_path: Path) -> None:
    _root, f = write_ws(tmp_path)
    _other, f2 = write_ws(tmp_path, "other")
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("init", "--from", str(f2))[0] == 0
    assert invoke("project", "list", "--json")[0] == 0
    assert {p["state"] for p in projects("project", "list").values()} == {"stopped"}

    assert invoke("up", "-w", "demo")[0] == 0
    assert invoke("up", "-w", "other", "--only", "api")[0] == 0
    seen = projects("status", "--all")
    assert seen["demo"]["state"] == "running" and seen["other"]["state"] == "partly"
    assert (seen["demo"]["running_sessions"], seen["demo"]["expected_sessions"]) == (3, 3)
    assert (seen["other"]["running_sessions"], seen["other"]["expected_sessions"]) == (1, 3)
    assert all(isinstance(p["needs_you"], int) for p in seen.values())
    code, out = invoke("status", "--all", "--json")
    assert json.loads(out)["service"] == "running"
    assert projects("project", "list") == seen  # one computation for both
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
    assert invoke("up")[0] == 0
    assert invoke("down")[0] == 0
    conn = db.connect(env.database)
    api = repo.latest_conversation(conn, "demo", "api")
    c = repo.get_conversation(conn, api or "")
    assert c is not None and c.folder and c.claude_session_id and c.state == "stopped"
    kept = resumable.transcript_path(Path(c.folder), c.claude_session_id, home)
    assert wait(kept.exists)  # the fake claude keeps a transcript like the real one
    for t in (home / "projects").rglob("*.jsonl"):
        if t != kept:
            t.unlink()  # only api's conversation is still kept by Claude Code

    code, out = invoke("up", "--resume-last")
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
    invoke("down")


def test_down_stops_a_project_whose_definition_is_gone(
    env: paths.Locations, tmp_path: Path
) -> None:
    from rubban.launch import lock
    from rubban.store import db, repo

    _root, f = write_ws(tmp_path)
    _other, f2 = write_ws(tmp_path, "other")
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("init", "--from", str(f2))[0] == 0
    assert invoke("up", "-w", "demo")[0] == 0
    assert invoke("up", "-w", "other")[0] == 0

    # A definition that broke while running: `down -w` stops it by name, and says why.
    (env.workspaces / "other.toml").write_text("not = [valid")
    code, out = invoke("down", "-w", "other")
    assert code == 0, out
    assert "other" in out and tmux.owned_sessions("other") == []
    assert lock.running(env) == ["demo"]
    assert svc.running_pid(env) is not None  # demo still runs

    # A definition that was removed: `down --all` stops it too, and the service with it.
    assert invoke("up", "-w", "demo")[0] == 0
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
        f'[[members]]\nname = "shared"\npath = "{root / "api"}"\n'
    )
    assert invoke("init", "--from", str(other))[0] == 0
    assert invoke("up", "-w", "demo", "--no-lead")[0] == 0
    conn = db.connect(env.database)
    holder = repo.latest_conversation(conn, "demo", "api")
    conn.close()
    assert holder
    code, out = invoke("up", "-w", "other", "--no-lead")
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


def test_status_shows_each_members_brief_choice(env: paths.Locations, tmp_path: Path) -> None:
    """US6 scenario 5 (FR-051): `--show-config` lists the brief choice beside the inheritance
    choices, with the revision each session was given."""
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("member", "set", "api", "--brief", "on")[0] == 0
    r = cli.invoke(app, ["brief", "edit", "--from", "-"], input="# Brief")
    assert r.exit_code == 0, r.output
    assert invoke("up", "--no-lead")[0] == 0
    code, out = invoke("status", "--show-config", "--json")
    assert code == 0, out
    rows = {s["name"]: s for s in json.loads(out)["sessions"]}
    assert (rows["api"]["brief"], rows["api"]["brief_revision"]) == (True, 1)
    assert (rows["web"]["brief"], rows["web"]["brief_revision"]) == (False, None)
    assert (rows["api"]["worktrees"], rows["web"]["worktrees"]) == (False, False)  # FR-070
    code, out = invoke("status", "--show-config")
    assert "brief: on (this session got revision 1)" in out
    assert "brief: off (this session got revision -)" in out
    assert "separate copies: off" in out
    invoke("down")


def test_remote_control_is_chosen_per_project_member_and_launch(
    env: paths.Locations, tmp_path: Path
) -> None:
    """D-27: off by default; `project set`, `member set` and a one-off launch flag decide which
    sessions start with Claude Code's Remote Control, and `--show-config` says why."""
    from rubban.config import models as cfg

    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    saved = env.workspaces / "demo.toml"
    before = saved.read_text()
    for args in (("project", "set", "--remote-control", "maybe"),
                 ("project", "set", "--lead-remote-control", "yes"),
                 ("member", "set", "api", "--remote-control", "sometimes")):  # fmt: skip
        assert invoke(*args)[0] == 2, args
    assert saved.read_text() == before  # a refused change writes nothing
    code, out = invoke("member", "set", "api", "--remote-control", "on")
    assert code == 0 and msg("cli:remote_control.new_sessions_only") in out, out
    code, out = invoke("project", "set", "--lead-remote-control", "off")
    assert code == 0, out
    ws = cfg.load_workspace(saved)
    assert ws.remote_control is False and ws.member("api").remote_control is True  # type: ignore[union-attr]
    assert ws.lead.remote_control is False
    assert invoke("up", "--no-lead")[0] == 0
    code, out = invoke("status", "--show-config", "--json")
    rows = {s["name"]: s for s in json.loads(out)["sessions"]}
    assert "--remote-control=api" in rows["api"]["argv"]
    assert not any(a.startswith("--remote-control") for a in rows["web"]["argv"])
    assert (rows["api"]["remote_control_source"], rows["web"]["remote_control_source"]) == (
        "member", "project",
    )  # fmt: skip
    # Running sessions: what the pane says (INFO 8), the welcome box at its top, so a session
    # started without it reads off and one started with it reads on from its startup banner.
    assert rows["api"]["remote_control_reading"] == rows["web"]["remote_control_reading"] == "pane"
    assert (rows["api"]["remote_control"], rows["web"]["remote_control"]) == (True, False)
    code, out = invoke("status", "--show-config")
    # What its pane says (002 research F-rc): on, with the title it was started with.
    assert msg("cli:status.remote_control.member", state=msg("cli:status.rc_on_named", name="api"),
               next=msg("cli:status.on")) in out  # fmt: skip
    assert invoke("conv", "new", "--lead", "--no-remote-control",
                  "--remote-control-name", "Reel")[0] == 2  # a title turns it on  # fmt: skip
    assert invoke("conv", "new", "--lead", "--remote-control-name", "two\nlines")[0] == 2
    code, out = invoke("conv", "new", "--lead", "--remote-control-name", " Reel review ")
    assert code == 0, out  # this launch only, titled as chosen
    code, out = invoke("status", "--show-config", "--json")
    lead = json.loads(out)["lead"]
    assert "--remote-control=Reel review" in lead["argv"] and "--name=lead" in lead["argv"]
    assert lead["remote_control_next"] is False
    assert invoke("member", "set", "api", "--remote-control", "project")[0] == 0
    assert cfg.load_workspace(saved).member("api").remote_control is None  # type: ignore[union-attr]
    invoke("down")


def test_an_ended_session_says_what_it_started_with(locs: paths.Locations) -> None:
    """A session that is no longer running has no pane to read: `rub status` says what its
    command line started it with, in words that are not a claim about now (Principle V)."""
    from rubban.cli import session
    from rubban.config import models as cfg
    from rubban.store import db, repo

    conn = db.connect(locs.database)
    for argv, want in (
        (["claude", "--name=api", "--remote-control=Reel"],
         msg("cli:status.rc_started_on_named", name="Reel")),
        (["claude", "--name=api", "--remote-control"], msg("cli:status.rc_started_on")),
        (["claude", "--name=api"], msg("cli:status.rc_started_off")),
    ):  # fmt: skip
        lid = repo.record_launch(
            conn, workspace="demo", member="api", kind="member_session",
            tmux_session="rub_demo_api", tmux_window="claude", argv=argv, settings_path=None,
            cwd=str(locs.config),
        )  # fmt: skip
        repo.end_launch(conn, lid)
        lch = repo.get_launch(conn, lid)
        assert lch is not None
        got = session._rc_text(session._remote_control_now(lch))  # pyright: ignore[reportPrivateUsage]
        assert got == want
        assert got not in (msg("cli:status.rc_on"), msg("cli:status.rc_off"))
        # In JSON too, a consumer can tell it from a reading of the pane (INFO 8).
        ws = cfg.Workspace.model_validate({"name": "demo", "root": str(locs.config), "members": [
            {"name": "api", "path": str(locs.config)}]})  # fmt: skip
        shown = session._config_json(ws, lch)  # pyright: ignore[reportPrivateUsage]
        assert shown["remote_control_reading"] == "argv"
    conn.close()


def _written_rc(session: dict[str, object]) -> bool:
    """``remoteControlAtStartup`` in the settings file this launch was actually given."""
    data = json.loads(Path(str(session["settings"])).read_text())
    return data["remoteControlAtStartup"]


def _rc_args(session: dict[str, object]) -> list[str]:
    return [a for a in session["argv"] if a.startswith("--remote-control")]  # type: ignore[union-attr]


def test_each_launchs_settings_file_matches_its_remote_control_choice(
    env: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-27: project on, one member off: that member's argv has no --remote-control, and every
    launch's written settings file says remoteControlAtStartup exactly as its argv chose. A
    one-off resume / branch title is refused when blank, too long or with --with."""
    from rubban.store import db, repo

    home = tmp_path / "claude-home"
    (home / "projects").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("project", "set", "--remote-control", "on")[0] == 0
    assert invoke("member", "set", "web", "--remote-control", "off")[0] == 0
    assert invoke("up")[0] == 0
    code, out = invoke("status", "--show-config", "--json")
    assert code == 0, out
    shown = json.loads(out)
    rows = {s["name"]: s for s in shown["sessions"]}
    assert _rc_args(rows["api"]) == ["--remote-control=api"]
    assert _rc_args(rows["web"]) == []  # the member's own "off" beats the project's "on"
    assert _rc_args(shown["lead"]) == ["--remote-control=lead"]
    for s in (rows["api"], rows["web"], shown["lead"]):
        assert _written_rc(s) is bool(_rc_args(s)), s["name"]

    # Refusals: exit 2, nothing launched.
    long = "x" * 81
    for args in (
        ("conv", "new", "--lead", "--remote-control-name", "   "),
        ("conv", "new", "--lead", "--remote-control-name", long),
        ("conv", "new", "--lead", "--remote-control-name", "-x"),
        ("conv", "new", "--lead", "--plan", "--with", "api", "--remote-control"),
        ("conv", "new", "--lead", "--plan", "--with", "api", "--no-remote-control"),
        ("conv", "new", "--lead", "--plan", "--with", "api", "--remote-control-name", "R"),
    ):
        assert invoke(*args)[0] == 2, args
    assert (
        msg("cli:conv.rc_name_empty")
        in invoke("conv", "new", "--lead", "--remote-control-name", "")[1]
    )
    assert (
        msg("cli:conv.rc_name_too_long", max=80)
        in invoke("conv", "new", "--lead", "--remote-control-name", long)[1]
    )
    assert (
        msg("cli:conv.remote_control_with")
        in invoke("conv", "new", "--lead", "--plan", "--with", "api", "--remote-control")[1]
    )

    assert invoke("down")[0] == 0
    conn = db.connect(env.database)
    web = repo.latest_conversation(conn, "demo", "web") or ""
    assert web
    for verb in ("resume", "branch"):
        assert invoke("conv", verb, web, "--remote-control-name", "")[0] == 2, verb
        assert invoke("conv", verb, web, "--remote-control-name", long)[0] == 2, verb
        assert invoke("conv", verb, web, "--no-remote-control",
                      "--remote-control-name", "R")[0] == 2, verb  # fmt: skip
    # The member is off, but this one resume is titled: argv and settings file both say on.
    code, out = invoke("conv", "resume", web, "--yes", "--remote-control-name", " Night shift ")
    assert code == 0, out
    resumed = {s["name"]: s for s in json.loads(invoke("status", "--show-config", "--json")[1])[
        "sessions"]}["web"]  # fmt: skip
    assert _rc_args(resumed) == ["--remote-control=Night shift"] and _written_rc(resumed) is True
    assert invoke("conv", "stop", web, "--yes")[0] == 0
    code, out = invoke("conv", "branch", web, "--remote-control-name", "Fork")
    assert code == 0, out
    branched = {s["name"]: s for s in json.loads(invoke("status", "--show-config", "--json")[1])[
        "sessions"]}["web"]  # fmt: skip
    assert _rc_args(branched) == ["--remote-control=Fork"] and _written_rc(branched) is True
    assert branched["settings"] != resumed["settings"]  # each launch its own file
    conn.close()
    invoke("down")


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
