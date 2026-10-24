"""Lead lifecycle: on by default, skippable, startable and stoppable on its own (FR-012a)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rubban import paths
from rubban.launch import tmux
from tests.integration.test_up_down import env, invoke, wait, write_ws  # noqa: F401 (fixture)


def lead_state() -> str:
    return json.loads(invoke("status", "--json")[1])["lead"]["state"]


def test_lead_default_skip_and_standalone(env: paths.Locations, tmp_path: Path) -> None:  # noqa: F811
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0

    assert invoke("up", "-w", "demo", "--all-members", "--no-lead")[0] == 0
    assert tmux.find("rub_demo_lead") is None
    assert lead_state() == "not_running"

    assert invoke("lead", "start")[0] == 0
    assert tmux.find("rub_demo_lead") is not None
    assert lead_state() == "running"
    assert tmux.find("rub_demo_api") is not None  # members untouched

    assert invoke("lead", "stop")[0] == 0
    assert tmux.find("rub_demo_lead") is None
    assert tmux.find("rub_demo_api") is not None
    assert lead_state() == "not_running"
    invoke("down", "-w", "demo")


def test_lead_disabled_in_config(env: paths.Locations, tmp_path: Path) -> None:  # noqa: F811
    _root, f = write_ws(tmp_path)
    f.write_text(f.read_text().replace("[[members]]", "[lead]\nenabled = false\n\n[[members]]", 1))
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("up", "-w", "demo", "--all-members")[0] == 0
    assert tmux.find("rub_demo_lead") is None
    assert lead_state() == "not_running"
    invoke("down", "-w", "demo")


def test_lead_started_by_default(env: paths.Locations, tmp_path: Path) -> None:  # noqa: F811
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    code, out = invoke("up", "-w", "demo", "--all-members")
    assert code == 0, out
    assert tmux.find("rub_demo_lead") is not None
    assert wait(lambda: lead_state() == "running")
    invoke("down", "-w", "demo")
    assert tmux.find("rub_demo_lead") is None


def test_restarts_leave_no_empty_conversations_or_gaps(
    env: paths.Locations,  # noqa: F811
    tmp_path: Path,
) -> None:
    """011: each ``rub up`` starts the lead in a new conversation; one nobody used is gone by the
    next, which takes its number."""
    from rubban.store import db

    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    for _ in range(3):
        assert invoke("up", "-w", "demo")[0] == 0
        invoke("down", "-w", "demo")
    conn = db.connect(env.database)
    rows = conn.execute("SELECT number FROM ticket").fetchall()
    assert [r[0] for r in rows] == [1]
    assert conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0] == 1


def test_dead_lead_is_restarted(env: paths.Locations, tmp_path: Path) -> None:  # noqa: F811
    import subprocess

    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("up", "-w", "demo", "--all-members")[0] == 0
    # The lead's claude exits; tmux keeps the dead pane (remain-on-exit).
    import os

    sock = os.environ["RUBBAN_TMUX_SOCKET"]
    window = tmux.windows("rub_demo_lead")[0].name  # 011: the thread's own window
    subprocess.run(
        ["tmux", "-L", sock, "respawn-pane", "-k", "-t", f"=rub_demo_lead:={window}", "exit 0"],
        check=True,
    )
    assert wait(lambda: tmux.claude_dead("rub_demo_lead", window))
    code, out = invoke("lead", "start")
    assert code == 0 and "started" in out, out
    assert any(not w.dead for w in tmux.windows("rub_demo_lead"))
    invoke("down", "-w", "demo")


def test_lead_plan_with_members_from_the_cli(env: paths.Locations, tmp_path: Path) -> None:  # noqa: F811
    """FR-041 (T075): `rub conv new --lead --plan --with M…` starts the lead's plan conversation
    and one linked plan conversation per member; the lead's roster names them; a resume of the
    lead keeps naming them."""
    from rubban.config import models as cfg
    from rubban.launch import conversation as conv
    from rubban.store import db, repo

    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    code, out = invoke("conv", "new", "--lead", "--plan", "--with", "api", "--with", "web")
    assert code == 0, out
    conn = db.connect(env.database)
    lead = repo.latest_conversation(conn, "demo", None)
    assert lead is not None
    members = repo.plan_member_conversations(conn, lead)
    assert sorted(str(m.member) for m in members) == ["api", "web"]
    assert all(m.start_mode == "plan" and m.state == "running" for m in members)

    def roster() -> str:  # 012 research R2: the running lead launch's appended prompt
        lch = next(x for x in reversed(repo.active_launches(conn, "demo"))
                   if x.kind == "lead_session")  # fmt: skip
        flag = "--append-system-prompt-file="
        return Path(next(a for a in lch.argv if a.startswith(flag))[len(flag) :]).read_text()

    assert "one plan across the members" in roster()
    assert "- **api**\n- **web**" in roster()
    assert tmux.find("rub_demo_api") is not None and tmux.find("rub_demo_web") is not None
    # Refused combinations change nothing.
    assert invoke("conv", "new", "api", "--with", "web")[0] == 2
    assert invoke("conv", "new", "--lead", "--with", "web")[0] == 2
    # The lead's resume keeps the plan section; a normal lead start has none.
    ws = cfg.load_workspace(env.workspaces / "demo.toml")
    conv.stop(conn, ws, lead, locs=env)
    assert wait(lambda: tmux.claude_dead("rub_demo_lead") or tmux.find("rub_demo_lead") is None)
    conv.resume(env, conn, ws, lead, allow_unknown=True)
    assert "- **api**\n- **web**" in roster()
    conv.stop(conn, ws, lead, locs=env)
    conv.start(env, conn, ws, member=None)
    assert "one plan across" not in roster()
    invoke("down", "-w", "demo")


def test_a_held_member_folder_is_reported_alone(env: paths.Locations, tmp_path: Path) -> None:  # noqa: F811
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("conv", "new", "web")[0] == 0  # web's folder is now held
    code, out = invoke("conv", "new", "--lead", "--plan", "--with", "api,web")
    assert code == 4, out  # the contract's "folder held" exit, after reporting each member
    assert "Started plan conversation" in out and "with api" in out
    assert "Could not start a plan conversation with web" in out
    assert tmux.find("rub_demo_lead") is not None and tmux.find("rub_demo_api") is not None
    invoke("down", "-w", "demo")


def test_lead_stop_stops_its_conversation(env: paths.Locations, tmp_path: Path) -> None:  # noqa: F811
    """akhiq review E1: `rub lead stop` ends the lead's conversation as a project stop does."""
    from rubban.store import db, repo

    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("lead", "start")[0] == 0
    conn = db.connect(env.database)
    lead = repo.latest_conversation(conn, "demo", None)
    assert lead is not None and repo.is_live(conn, lead)
    assert invoke("lead", "stop")[0] == 0
    c = repo.get_conversation(conn, lead)
    assert c is not None and c.state == "stopped" and not repo.is_live(conn, lead)
    assert "stopped" in [e.kind for e in repo.lifecycle_events(conn, lead)]
    invoke("down", "-w", "demo")


def test_up_reports_a_refused_lead_and_exits_partial(
    env: paths.Locations,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """akhiq review E2, E3."""
    from rubban.launch import lock

    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    monkeypatch.setattr(lock, "LAUNCH_WAIT", 0.2)
    with lock.launching(env, "demo", "lead"):  # another start holds the lead right now
        code, out = invoke("up", "-w", "demo", "--all-members")
    assert code == 5, out  # PARTIAL, not 0
    assert "lead not started: refused (launch_busy)" in out
    with lock.launching(env, "demo", "lead"):
        code, out = invoke("lead", "start")
    assert code == 5 and "launch_busy" in out, out
    invoke("down", "-w", "demo")


# --- 012: a lead in a folder the owner chose (FR-035 to FR-039, research R2, R3, R6) ----------


def _snapshot(folder: Path) -> dict[str, tuple[int, int, bytes]]:
    """Every entry under ``folder`` with its mode, mtime and contents (files)."""
    out: dict[str, tuple[int, int, bytes]] = {}
    for p in sorted(folder.rglob("*")):
        st = p.lstat()
        out[str(p.relative_to(folder))] = (st.st_mode, st.st_mtime_ns,
                                            p.read_bytes() if p.is_file() else b"")  # fmt: skip
    st = folder.stat()
    out["."] = (st.st_mode, st.st_mtime_ns, b"")
    return out


def _chosen(locs: paths.Locations, ws, folder: Path, **lead: object):  # type: ignore[no-untyped-def]
    from rubban.config import models as cfg

    chosen = ws.lead.model_copy(update={"folder": folder, **lead})
    new = ws.model_copy(update={"lead": chosen})
    cfg.save_workspace(locs, new)
    return cfg.load_workspace(locs.workspaces / f"{ws.name}.toml")


def test_sc008_a_lead_in_a_chosen_folder_changes_nothing_in_it(  # type: ignore[no-untyped-def]
    locs: paths.Locations, ws, tmp_path: Path
) -> None:
    """SC-008: start + stop of a lead in a chosen folder leaves the folder exactly as it was
    (names, modes, mtimes, contents); it runs there with the roster in its appended prompt,
    excludes what the owner did not keep and gets no ``plansDirectory`` (research R3, H2)."""
    from rubban.launch import conversation as conv
    from rubban.store import db, repo
    from tests.integration.test_conversation_launch import argvs, started, window_alive

    notes = tmp_path / "notes"
    (notes / "docs").mkdir(parents=True)
    (notes / "CLAUDE.md").write_text("notes rules\n")
    (notes / "docs" / "a.md").write_text("a\n")
    parent_rules = tmp_path / "CLAUDE.md"
    parent_rules.write_text("parent rules\n")
    ws = _chosen(locs, ws, notes)
    before = _snapshot(notes)
    conn = db.connect(locs.database)
    s = conv.start(locs, conn, ws, member=None, mode="plan")
    assert started(tmp_path, 1) and wait(lambda: window_alive("rub_demo_lead"))
    launch = repo.get_launch(conn, s.launch_id)
    assert launch is not None and launch.cwd == str(notes) and launch.roster_hash
    settings = json.loads(Path(str(launch.settings_path)).read_text())
    assert str(parent_rules.resolve()) in settings["claudeMdExcludes"]  # not kept: excluded
    assert "plansDirectory" not in settings  # never relative in a chosen folder
    argv = argvs(tmp_path)[0]
    prompt = next(a.split("=", 1)[1] for a in argv if a.startswith("--append-system-prompt-file="))
    assert Path(prompt).is_relative_to(locs.state) and "**api**" in Path(prompt).read_text()
    assert repo.folder_holder(conn, str(notes.resolve())) == s.conversation_id
    conv.stop(conn, ws, s.conversation_id, locs=locs)
    assert _snapshot(notes) == before
    assert not (conv.lead_dir(locs, "demo") / "CLAUDE.md").exists()


def test_a_missing_chosen_lead_folder_refuses_the_start(  # type: ignore[no-untyped-def]
    locs: paths.Locations, ws, tmp_path: Path
) -> None:
    """FR-039: a chosen folder deleted since is ``lead_folder_missing``; the project still
    loads and nothing is recorded or created."""
    from rubban.launch import conversation as conv
    from rubban.store import db

    gone = tmp_path / "gone"
    gone.mkdir()
    ws = _chosen(locs, ws, gone)
    gone.rmdir()
    conn = db.connect(locs.database)
    with pytest.raises(conv.LaunchRefusedError) as exc:
        conv.start(locs, conn, ws, member=None)
    assert exc.value.code == "lead_folder_missing" and not gone.exists()
    assert conn.execute("SELECT COUNT(*) FROM launch_record").fetchone()[0] == 0
