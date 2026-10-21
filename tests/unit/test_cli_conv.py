"""`rub conv …` (002 T049, contracts/cli.md) against a private tmux server and the fake claude.

Every command goes through the shared launch module; refusals map to the contract's exit codes;
conversations are named by a full id or a unique prefix of at least eight characters.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from rubban import paths
from rubban.cli import app
from rubban.cli import conversation as cli_conv
from rubban.config import models as cfg
from rubban.launch import conversation as conv
from rubban.launch import resumable, tmux
from rubban.messages import msg
from rubban.service import runner
from rubban.store import db, repo

cli = CliRunner()


def wait(pred: Callable[[], bool], timeout: float = 8.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def argvs(tmp_path: Path) -> list[list[str]]:
    log = tmp_path / "argv.jsonl"
    if not log.exists():
        return []
    return [json.loads(line)["argv"] for line in log.read_text().splitlines()]


def invoke(*args: str, stdin: str | None = None) -> tuple[int, str]:
    r = cli.invoke(app, ["conv", *args], input=stdin)
    return r.exit_code, r.output


def listed() -> list[dict[str, object]]:
    code, out = invoke("list", "--json")
    assert code == 0, out
    return json.loads(out)["conversations"]


@pytest.fixture
def ws(
    locs: paths.Locations, tmp_path: Path, fake_claude_bin: Path, tmux_socket: str,
    monkeypatch: pytest.MonkeyPatch,
) -> cfg.Workspace:  # fmt: skip
    del fake_claude_bin, tmux_socket
    root = tmp_path / "root"
    for m in ("api", "web"):
        (root / m / ".git").mkdir(parents=True)
    monkeypatch.setenv("FAKE_CLAUDE_ARGV_LOG", str(tmp_path / "argv.jsonl"))
    monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", "")
    # Resumability is a stat of Claude Code's own folder: a private, empty one per test.
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-home"))
    monkeypatch.setenv("FAKE_CLAUDE_NO_TRANSCRIPT", "1")  # this test places transcripts itself
    monkeypatch.setattr(conv, "claude_version", lambda: (2, 1, 304))
    # The service that receives hooks is not under test here: report it as already running.
    monkeypatch.setattr(runner, "running_pid", lambda _locs: 1)  # pyright: ignore[reportUnknownLambdaType]
    w = cfg.Workspace.model_validate({
        "name": "demo", "root": str(root),
        "members": [{"name": "api", "path": str(root / "api")},
                    {"name": "web", "path": str(root / "web")}],
    })  # fmt: skip
    cfg.save_workspace(locs, w)
    return w


def keep_transcript(tmp_path: Path, c: repo.Conversation) -> None:
    """What Claude Code leaves behind for a conversation it can resume (research S6)."""
    assert c.folder and c.claude_session_id
    path = resumable.transcript_path(Path(c.folder), c.claude_session_id, tmp_path / "claude-home")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n")


def only(conn_path: Path) -> repo.Conversation:
    conn = db.connect(conn_path)
    rows = conn.execute("SELECT id FROM conversation ORDER BY created_at").fetchall()
    c = repo.get_conversation(conn, rows[-1]["id"])
    assert c is not None
    return c


# --- short ids ----------------------------------------------------------------------------------


def test_short_ids_are_unique_prefixes_of_at_least_eight() -> None:
    ids = [
        "0199f3a2-7c1e-7000-8000-000000000001",
        "0199f3a2-7c1e-7000-8000-000000000002",
        "0199f3b9-0000-7000-8000-000000000003",
    ]
    shorts = cli_conv.short_ids(ids)
    assert shorts[ids[2]] == "0199f3b9"
    assert shorts[ids[0]] == ids[0] and shorts[ids[1]] == ids[1]  # differ only at the end
    for cid, short in shorts.items():
        assert cli_conv.resolve(short, ids) == cid


def test_resolve_refuses_short_ambiguous_and_unknown() -> None:
    ids = ["0199f3a2-aaaa", "0199f3a2-bbbb"]
    for ref in ("0199f3a", "0199f3a2", "ffffffff"):  # too short, ambiguous, unknown
        with pytest.raises(typer.Exit) as exc:
            cli_conv.resolve(ref, ids)
        assert exc.value.exit_code == 2
    assert cli_conv.resolve("0199F3A2-B", ids) == "0199f3a2-bbbb"


def test_cli_ambiguous_and_too_short_are_usage_errors(
    locs: paths.Locations, ws: cfg.Workspace
) -> None:
    conn = db.connect(locs.database)
    a = repo.create_conversation(conn, workspace="demo", member="api", folder=None, state="stopped")
    b = repo.create_conversation(conn, workspace="demo", member="web", folder=None, state="stopped")
    assert a[:8] == b[:8]  # time-ordered ids made together share their first characters
    code, out = invoke("stop", a[:8], "--yes")
    assert code == 2 and a[:8] in out
    assert invoke("stop", a[:5], "--yes")[0] == 2
    assert invoke("stop", "ffffffff", "--yes")[0] == 2
    code, out = invoke("stop", a, "--yes")  # a full id always resolves
    assert code == 0, out


# --- list ---------------------------------------------------------------------------------------


def test_list_empty_human_and_json(ws: cfg.Workspace) -> None:
    code, out = invoke("list")
    assert code == 0 and "demo" in out
    code, out = invoke("list", "--json")
    assert code == 0
    assert json.loads(out) == {"project": "demo", "conversations": []}


def test_list_rejects_bad_filters(ws: cfg.Workspace) -> None:
    assert invoke("list", "--state", "sleeping")[0] == 2
    assert invoke("list", "--since", "yesterday")[0] == 2
    assert invoke("list", "--member", "api", "--lead")[0] == 2


def test_new_list_stop_resume_branch(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    code, out = invoke("new", "api")
    assert code == 0, out
    c = only(locs.database)
    assert c.member == "api" and c.claude_session_id
    assert wait(lambda: len(argvs(tmp_path)) == 1)
    assert f"--session-id={c.claude_session_id}" in argvs(tmp_path)[0]
    events = repo.lifecycle_events(db.connect(locs.database), c.id)
    assert [(e.kind, e.source) for e in events] == [("started", "cli")]

    [item] = listed()
    assert item["id"] == c.id and item["state"] == "running" and item["running"] is True
    assert str(c.id).startswith(str(item["short_id"])) and len(str(item["short_id"])) >= 8
    assert item["member"] == "api" and item["start_mode"] == "normal"
    # Claude Code's folder cannot be looked at: unknown, never a guess (Constitution V).
    assert item["resumable"] == {"value": "unknown", "reason": None}
    assert item["state_source"] == "cli" and item["state_at"]
    short = str(item["short_id"])
    code, out = invoke("list")
    assert code == 0 and short in out and "running" in out and "api" in out

    # The folder is held: the second start is refused with exit 4, naming the holder.
    code, out = invoke("new", "api")
    assert code == 4 and short in out

    # Stop asks first; declining stops nothing.
    code, _out = invoke("stop", short, stdin="n\n")
    assert code == 2 and listed()[0]["running"] is True
    code, out = invoke("stop", short, "--yes")
    assert code == 0, out
    assert only(locs.database).state == "stopped"
    # 005: the session reads "Stopped" by a rub command, recorded with the stop (R1).
    stop = repo.last_stop(db.connect(locs.database), "demo", "api", "member_session")
    assert stop is not None and stop[0] == "cli"
    assert invoke("stop", short, "--yes")[0] == 0  # already stopped: says so, no error

    # Resume: unknown refuses without --yes; "no" (expired) refuses with exit 3.
    assert invoke("resume", short)[0] == 3
    (tmp_path / "claude-home" / "projects").mkdir(parents=True)
    code, out = invoke("resume", short, "--yes")
    assert code == 3, out  # the projects folder is readable and the transcript is gone
    assert listed()[0]["resumable"] == {"value": "no", "reason": "expired"}
    keep_transcript(tmp_path, c)
    assert listed()[0]["resumable"] == {"value": "available", "reason": None}
    code, out = invoke("resume", short)
    assert code == 0, out
    assert wait(lambda: len(argvs(tmp_path)) == 2)
    assert f"--resume={c.claude_session_id}" in argvs(tmp_path)[1]
    assert invoke("resume", short)[0] == 4  # already running

    # Branch: the origin's folder must be free, so stop it first.
    assert invoke("branch", short)[0] == 4
    assert invoke("stop", short, "--yes")[0] == 0
    code, out = invoke("branch", short)
    assert code == 0, out
    new = only(locs.database)
    assert new.id != c.id and new.origin == "branch" and new.origin_id == c.id
    assert wait(lambda: len(argvs(tmp_path)) == 3)
    assert "--fork-session" in argvs(tmp_path)[2]


def test_new_related_and_lead_plan(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    assert invoke("new", "web")[0] == 0
    first = only(locs.database)
    assert wait(lambda: len(argvs(tmp_path)) == 1)
    assert invoke("stop", first.id, "--yes")[0] == 0
    code, out = invoke("new", "--related", first.id[:13])
    assert code == 0, out
    related = only(locs.database)
    assert related.member == "web" and related.origin == "related"
    assert related.origin_id == first.id

    code, out = invoke("new", "--lead", "--plan")
    assert code == 0, out
    lead = only(locs.database)
    assert lead.member is None and lead.start_mode == "plan"
    assert wait(lambda: len(argvs(tmp_path)) == 3)
    assert "--permission-mode=plan" in argvs(tmp_path)[2]
    code, out = invoke("list", "--lead", "--json")
    assert [i["id"] for i in json.loads(out)["conversations"]] == [lead.id]
    assert json.loads(out)["conversations"][0]["start_mode"] == "plan"
    code, out = invoke("list", "--member", "web", "--state", "running", "--json")
    assert [i["id"] for i in json.loads(out)["conversations"]] == [related.id]


# --- refusals -----------------------------------------------------------------------------------


def test_rub_down_records_a_stop_by_a_rub_command(locs: paths.Locations, ws: cfg.Workspace) -> None:
    """005 R1: `rub down` stops each session with ``ended_by='cli'``, so it reads "Stopped"."""
    from rubban.launch import project as project_mod

    assert invoke("new", "web")[0] == 0
    conn = db.connect(locs.database)
    # What `rub down` runs per project (cli/session.py _stop_one); the command itself would also
    # stop the service, which this fixture reports as running.
    project_mod.stop_project(conn, "demo", locs=locs)
    stop = repo.last_stop(conn, "demo", "web", "member_session")
    assert stop is not None and stop[0] == "cli"
    assert repo.last_stop(conn, "demo", "api", "member_session") is None  # never ran


def test_target_must_be_exactly_one(ws: cfg.Workspace) -> None:
    assert invoke("new")[0] == 2
    assert invoke("new", "api", "--lead")[0] == 2


def test_refusal_exit_codes(
    locs: paths.Locations, ws: cfg.Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert invoke("new", "nobody")[0] == 2  # unknown_member
    monkeypatch.setattr(conv, "claude_version", lambda: (2, 1, 303))
    code, out = invoke("new", "api", "--plan")
    assert code == 6 and "plan_mode" in out  # unsupported (FR-083)
    monkeypatch.setattr(conv, "claude_version", lambda: (2, 1, 304))
    ws.members[0].path.rename(ws.members[0].path.with_name("gone"))
    assert invoke("new", "api")[0] == 3  # missing_path

    def busy(*_a: object, **_k: object) -> conv.Started:
        raise conv.LaunchRefusedError("launch_busy")

    monkeypatch.setattr(conv, "start", busy)
    assert invoke("new", "web")[0] == 4
    conn = db.connect(locs.database)
    assert conn.execute("SELECT COUNT(*) FROM conversation").fetchone()[0] == 0
    # Nothing started: the project is not recorded as running (review I11), so `down --all` and
    # the service's keep-alive do not count it.
    assert not (locs.state / "running" / "demo").exists()


def test_never_bound_is_not_resumable(locs: paths.Locations, ws: cfg.Workspace) -> None:
    conn = db.connect(locs.database)
    cid = repo.create_conversation(
        conn, workspace="demo", member="api", folder=str(ws.members[0].path), state="stopped"
    )
    code, out = invoke("resume", cid)
    assert code == 3 and out
    [item] = listed()
    assert item["resumable"] == {"value": "no", "reason": "never_bound"}
    assert item["running"] is False and item["permission_mode"] == {
        "value": None, "source": None, "age_seconds": None
    }  # fmt: skip


# --- attach -------------------------------------------------------------------------------------


def test_attach_opens_the_conversations_window(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert invoke("new", "api")[0] == 0
    c = only(locs.database)
    assert wait(lambda: len(argvs(tmp_path)) == 1)
    seen: list[list[str]] = []
    monkeypatch.setattr(cli_conv.os, "execv", lambda _p, argv: seen.append(list(argv)))  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    code, out = invoke("attach", c.id[:13])
    assert code == 0, out
    assert seen == [tmux.view_argv("rub_demo_api", "claude")]
    assert invoke("stop", c.id, "--yes")[0] == 0
    assert invoke("attach", c.id)[0] == 3


# --- organise and find (002 US4: T063, T067) ----------------------------------------------------


def stopped(locs: paths.Locations, ws: cfg.Workspace, member: str = "api") -> str:
    conn = db.connect(locs.database)
    path = next(m.path for m in ws.members if m.name == member)
    cid = repo.create_conversation(
        conn, workspace="demo", member=member, folder=str(path), state="stopped"
    )
    conn.close()
    return cid


def test_rename_follows_the_boards_title_rules(locs: paths.Locations, ws: cfg.Workspace) -> None:
    cid = stopped(locs, ws)
    for bad in ("   ", "bell\x07here", "x" * 201):
        assert invoke("rename", cid, bad)[0] == 2
    code, out = invoke("rename", cid, "  Harbour lights  ")
    assert code == 0, out
    conn = db.connect(locs.database)
    c = repo.get_conversation(conn, cid)
    assert c is not None and c.title == "Harbour lights" and c.title_source == "user"
    [e] = repo.lifecycle_events(conn, cid)
    assert (e.kind, e.source, e.detail) == ("renamed", "cli", {"title_length": 14})


def test_archive_unarchive_and_a_running_one_is_refused(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    cid = stopped(locs, ws, "web")
    assert invoke("archive", cid)[0] == 0
    assert listed() == []  # archived ones leave the list
    code, out = invoke("list", "--state", "archived", "--json")
    assert [i["id"] for i in json.loads(out)["conversations"]] == [cid]
    assert invoke("unarchive", cid)[0] == 0
    conn = db.connect(locs.database)
    c = repo.get_conversation(conn, cid)
    assert c is not None and c.state == "stopped"
    kinds = [(e.kind, e.source) for e in repo.lifecycle_events(conn, cid)]
    assert kinds == [("archived", "cli"), ("unarchived", "cli")]

    assert invoke("new", "api")[0] == 0
    running = only(locs.database)
    assert wait(lambda: len(argvs(tmp_path)) == 1)
    code, out = invoke("archive", running.id)
    assert code == 4 and "rub conv stop" in out  # contracts/cli.md: stop first


def test_clear_asks_first_and_leaves_claude_codes_history(
    locs: paths.Locations, ws: cfg.Workspace
) -> None:
    cid = stopped(locs, ws)
    conn = db.connect(locs.database)
    repo.add_conversation_message(
        conn, conversation_id=cid, author="user", text="kept until cleared",
        max_age_days=None, max_messages=None,
    )  # fmt: skip
    assert invoke("clear", cid, stdin="n\n")[0] == 2
    assert repo.conversation_messages(conn, cid).messages
    code, out = invoke("clear", cid, "--yes")
    assert code == 0, out
    assert "(1 " in out and "Claude Code" in out
    assert not repo.conversation_messages(conn, cid).messages
    assert [(e.kind, e.source) for e in repo.lifecycle_events(conn, cid)] == [("cleared", "cli")]


def test_search_titles_and_records(locs: paths.Locations, ws: cfg.Workspace) -> None:
    from rubban.service import auth

    cid = stopped(locs, ws)
    assert invoke("rename", cid, "Harbour lights")[0] == 0
    conn = db.connect(locs.database)
    repo.add_conversation_message(
        conn, conversation_id=cid, author="agent", text="the harbour crane is fixed",
        max_age_days=None, max_messages=None,
    )  # fmt: skip
    assert invoke("search", "h")[0] == 2  # at least 2 characters
    assert invoke("search", "harbour", "--author", "someone")[0] == 2
    assert invoke("search", "harbour", "--author", "me")[0] == 3  # no owner yet
    assert invoke("search", "harbour", "--since", "soon")[0] == 2

    code, out = invoke("search", "harbour", "--json")
    assert code == 0, out
    data = json.loads(out)
    assert data["scope"] == "records_and_titles"
    assert {h["kind"] for h in data["hits"]} == {"title", "message"}
    assert all(h["conversation"] == cid and h["project"] == "demo" for h in data["hits"])
    code, out = invoke("search", "harbour", "--author", "agent", "--json")
    assert [h["kind"] for h in json.loads(out)["hits"]] == ["message"]
    code, out = invoke("search", "harbour", "--until", "2000-01-01", "--json")
    assert json.loads(out)["hits"] == []

    r = cli.invoke(app, ["conv", "search", "crane"])
    assert r.exit_code == 0 and "Rubban's records only" in r.stderr
    assert "crane" in r.stdout and "Harbour lights" in r.stdout

    auth.create_user(conn, "owner", "a long enough password")
    code, out = invoke("search", "harbour", "--author", "me", "--json")
    assert code == 0 and json.loads(out)["hits"] == []  # the owner wrote nothing


def test_new_with_a_preset(locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path) -> None:
    assert invoke("new", "api", "--preset", "nope")[0] == 2
    with_preset = cfg.Workspace.model_validate(
        ws.model_dump(by_alias=True) | {"presets": [{"name": "planner", "mode": "plan"}]}
    )
    cfg.save_workspace(locs, with_preset)
    code, out = invoke("new", "api", "--preset", "planner")
    assert code == 0, out
    assert only(locs.database).start_mode == "plan"
    assert wait(lambda: len(argvs(tmp_path)) == 1)
    assert "--permission-mode=plan" in argvs(tmp_path)[0]


# --- Remote Control as a one-off launch choice (D-27): refused before anything starts --------

LONG = "x" * 81
NO_RC = "--no-remote-control"


BAD_RC_CHOICES = [
    (("new", "--lead", "--remote-control-name", "   "), "cli:conv.rc_name_empty"),
    (("new", "--lead", "--remote-control-name", LONG), "cli:conv.rc_name_too_long"),
    (("new", "--lead", "--remote-control-name", "two\nlines"), "cli:conv.rc_name_invalid"),
    (("new", "--lead", "--remote-control-name", "-x"), "cli:conv.rc_name_invalid"),
    (("new", "--lead", NO_RC, "--remote-control-name", "Reel"),  # a title turns it on
     "cli:conv.rc_name_without_remote_control"),
    (("new", "--lead", "--plan", "--with", "api", "--remote-control"),
     "cli:conv.remote_control_with"),
    (("new", "--lead", "--plan", "--with", "api", NO_RC), "cli:conv.remote_control_with"),
    (("new", "--lead", "--plan", "--with", "api", "--remote-control-name", "R"),
     "cli:conv.remote_control_with"),
    *[((verb, "0123456789abcdef", *rest), key) for verb in ("resume", "branch")
      for rest, key in ((("--remote-control-name", ""), "cli:conv.rc_name_empty"),
                        (("--remote-control-name", LONG), "cli:conv.rc_name_too_long"),
                        ((NO_RC, "--remote-control-name", "R"),
                         "cli:conv.rc_name_without_remote_control"))],
]  # fmt: skip


def test_a_bad_remote_control_choice_is_a_usage_error(locs: paths.Locations) -> None:
    """Each refusal names its own reason: an unknown conversation or a missing project would
    also exit 2, so the message proves which check refused."""
    for args, key in BAD_RC_CHOICES:
        code, out = invoke(*args)
        assert code == 2 and msg(key, max=80) in out, (args, out)


def test_an_ended_session_says_what_it_started_with(locs: paths.Locations) -> None:
    """`rub status` says what a session's command line started it with, in words that are not a
    claim about now (Principle V): only the board knows that, from the session's hooks."""
    from rubban.cli import session

    conn = db.connect(locs.database)
    ws = cfg.Workspace.model_validate({"name": "demo", "root": str(locs.config), "members": [
        {"name": "api", "path": str(locs.config)}]})  # fmt: skip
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
        assert session._rc_text(lch) == want  # pyright: ignore[reportPrivateUsage]
        # In JSON too, a consumer can tell it is what it started with (INFO 8).
        shown = session._config_json(ws, lch)  # pyright: ignore[reportPrivateUsage]
        assert shown["remote_control_reading"] == "argv"
    conn.close()
