"""`rub conv …` (002 T049, contracts/cli.md) against a private tmux server and the fake claude.

Every command goes through the shared launch module; refusals map to the contract's exit codes;
conversations are named by a full id or a unique prefix of at least eight characters.
"""

from __future__ import annotations

import json
import re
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
from rubban.launch import project as project_mod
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
    assert seen == [tmux.view_argv("rub_demo_api", "DE-1")]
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


# --- 011: rub ticket (contracts/cli.md) ---


def test_ages_read_as_words() -> None:
    """Human output says "5 days ago", never a count of seconds or a raw ISO time."""
    from rubban.cli import out as fmt

    assert fmt.ago(59) == msg("cli:out.age.just_now")
    assert (fmt.ago(60), fmt.ago(7200)) == ("1 minute ago", "2 hours ago")
    assert fmt.ago(464085) == "5 days ago"
    assert fmt.ago_iso("not a time") == "not a time"  # shown as written, never dropped


def ticket(*args: str) -> tuple[int, str]:
    r = cli.invoke(app, ["ticket", *args])
    return r.exit_code, r.output


def test_ticket_new_with_list_show_rename_and_remove(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    code, out = ticket("new", "--with", "web")
    assert code == 0, out
    assert msg("cli:ticket.started", ref="DE-1", who=msg("cli:conv.lead")) in out
    assert msg("cli:ticket.joined", ref="DE-1", who="web") in out
    code, out = ticket("list", "--json")
    assert code == 0, out
    [t] = json.loads(out)["tickets"]
    assert t["ref"] == "DE-1" and [r["agent"] for r in t["roster"]] == ["", "web"]
    assert [r["thread"] for r in t["roster"]] == ["DE-1", "DE-1-web"]
    for ref in ("1", "de-1", "DE-1-web"):  # a number, any case, a thread reference
        code, out = ticket("show", ref)
        assert code == 0 and "DE-1-web" in out, out
    assert ticket("show", "2")[0] == 2
    assert ticket("rename", "1", "Pricing page")[0] == 0
    assert json.loads(ticket("show", "1", "--json")[1])["title_source"] == "user"
    # A person's list is a table: headers from the catalogue, the title exactly as written
    # (Arabic in logical order, brackets not read as styling), no escape codes off a terminal.
    assert ticket("rename", "1", "[مسودة] صفحة الأسعار")[0] == 0
    code, out = ticket("list")
    title, header, row = out.splitlines()  # off a terminal: the box's title, no box characters
    assert code == 0 and "\x1b" not in out and row.startswith("DE-1  ") and row == row.rstrip()
    assert title == msg("cli:out.tickets_title", name="demo")
    cols = ("ref", "state", "title", "agents", "last_activity")
    assert re.split(r"\s{2,}", header) == [msg(f"cli:out.col.{c}") for c in cols]
    assert "[مسودة] صفحة الأسعار" in row and msg("cli:out.age.just_now") in row
    assert ticket("remove", "1", "")[0] == 2  # the agent it started on stays
    code, out = ticket("remove", "1", "web", "--yes")
    assert code == 0, out
    roster = json.loads(ticket("show", "1", "--json")[1])["roster"]
    assert [(r["agent"], r["removed_at"] is not None, r["running"]) for r in roster] == [
        ("", False, True), ("web", True, False)]  # fmt: skip
    # `rub conv` takes a thread reference too.
    code, out = invoke("stop", "DE-1", "--yes")
    assert code == 0, out


def test_ticket_new_on_a_busy_member_needs_alongside(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    assert ticket("new", "api")[0] == 0
    code, out = ticket("new", "api")
    assert code == 4, out  # FR-020: switch or run alongside, never by itself
    assert ticket("new", "api", "--alongside")[0] == 0
    assert [t["ref"] for t in json.loads(ticket("list", "--json")[1])["tickets"]] == [
        "DE-2", "DE-1"]  # fmt: skip


def test_ticket_add_switch_and_alongside(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """FR-020: a member busy in another conversation joins only by the user's choice."""
    assert ticket("new", "api")[0] == 0  # DE-1, started on api
    assert ticket("new")[0] == 0  # DE-2, on the lead
    assert ticket("add", "2", "api")[0] == 4  # busy in DE-1
    assert ticket("add", "2", "api", "--switch", "--alongside")[0] == 2
    code, out = ticket("add", "2", "api", "--alongside")
    assert code == 0, out
    assert ticket("add", "2", "api", "--alongside")[0] == 4  # already running there
    shown = {t["ref"]: t for t in json.loads(ticket("list", "--json")[1])["tickets"]}
    assert [r["running"] for r in shown["DE-1"]["roster"]] == [True]
    assert ticket("remove", "2", "api", "--yes")[0] == 0
    code, out = ticket("add", "2", "api", "--switch", "--yes")  # DE-1's api thread stops
    assert code == 0, out
    shown = {t["ref"]: t for t in json.loads(ticket("list", "--json")[1])["tickets"]}
    assert [r["running"] for r in shown["DE-1"]["roster"]] == [False]
    roster = [(r["agent"], r["running"]) for r in shown["DE-2"]["roster"]]
    assert roster == [("", True), ("api", True)]


def _as_session(launch_id: str) -> dict[str, str]:
    """The environment Rubban gives a launched session's own processes (011 R6), with a known
    secret (the launch keeps only its hash)."""
    from rubban.launch import settings

    conn = db.connect(paths.resolve().database)
    conn.execute("UPDATE launch_record SET hook_token_hash = ? WHERE id = ?",
                 (settings.token_hash("t0k3n"), launch_id))  # fmt: skip
    return {conv.LAUNCH_ENV: launch_id, conv.TOKEN_ENV: "t0k3n"}


def as_session(env: dict[str, str], *args: str) -> tuple[int, str]:
    r = cli.invoke(app, ["ticket", *args], env=env)
    return r.exit_code, r.output


def test_request_agent_is_for_the_lead_and_waits_for_the_user(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    assert ticket("new")[0] == 0
    conn = db.connect(locs.database)
    lead = next(lch for lch in repo.active_launches(conn, "demo") if lch.kind == "lead_session")
    # From a plain shell, or with a wrong secret: refused, whatever it names.
    assert ticket("request-agent", "api") == (3, "refused not_a_lead_session\n")
    forged = {conv.LAUNCH_ENV: lead.id, conv.TOKEN_ENV: "guess"}
    assert as_session(forged, "request-agent", "api")[0] == 3
    env = _as_session(lead.id)
    code, out = as_session(env, "request-agent", "api", "--wait", "0")
    assert code == 0 and out.startswith("pending "), out
    request = out.split()[1]
    assert request in ticket("requests")[1]
    assert as_session(env, "request-agent", "nobody")[1] == "refused unknown_member\n"
    code, out = ticket("approve", request)
    assert code == 0, out
    assert as_session(env, "request-agent", "--status", request)[1] == "joined DE-1-api\n"
    roster = as_session(env, "roster")[1].splitlines()
    assert roster == ["DE-1\tlead\trunning", "DE-1-api\tapi\trunning"]
    # A member's session is not the lead: it may neither ask for members nor read the roster
    # (and Rubban never gives it the launch secret to try with).
    member = next(lch for lch in repo.active_launches(conn, "demo") if lch.member == "api")
    assert as_session(_as_session(member.id), "request-agent", "web")[0] == 3
    assert as_session(_as_session(member.id), "roster")[0] == 3


def test_a_closed_conversation_is_never_resumed_and_takes_no_requests(
    locs: paths.Locations, ws: cfg.Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closing ends the lead's pending requests; a start never resumes the closed thread and a
    resume is refused, so the lead never goes on asking for agents that nothing can start."""
    assert ticket("new")[0] == 0
    conn = db.connect(locs.database)
    lead = next(lch for lch in repo.active_launches(conn, "demo") if lch.kind == "lead_session")
    env = _as_session(lead.id)
    code, out = as_session(env, "request-agent", "api", "--wait", "0")
    assert code == 0 and out.startswith("pending "), out
    request = out.split()[1]
    current = repo.current_session(conn, lead.id)
    assert current is not None
    assert ticket("close", "1", "--yes")[0] == 0
    assert repo.get_agent_request(conn, request).state == "expired"  # type: ignore[union-attr]
    assert request not in ticket("requests")[1]
    assert repo.get_conversation(conn, current[0]).state == "stopped"  # type: ignore[union-attr]
    monkeypatch.setattr(resumable, "check", lambda c, v: resumable.Resumable("available", None))
    assert project_mod.last_resumable(conn, ws, None, None) != current[0]
    with pytest.raises(conv.LaunchRefusedError) as refused:
        conv.resume(locs, conn, ws, current[0], origin="cli")
    assert refused.value.code == "ticket_closed"


def test_013_suggest_close_is_the_leads_and_closes_nothing(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    assert ticket("new", "--with", "api")[0] == 0
    conn = db.connect(locs.database)
    lead = next(lch for lch in repo.active_launches(conn, "demo") if lch.kind == "lead_session")
    member = next(lch for lch in repo.active_launches(conn, "demo") if lch.member == "api")
    assert ticket("suggest-close", "done") == (3, "refused not_a_lead_session\n")
    assert as_session(_as_session(member.id), "suggest-close", "done")[0] == 3
    env = _as_session(lead.id)
    assert as_session(env, "suggest-close", "finished")[1] == "refused bad_outcome\n"
    assert as_session(env, "suggest-close", "done", "--note", "All published.") == (
        0, "suggested\n")  # fmt: skip
    shown = json.loads(ticket("show", "1", "--json")[1])
    assert shown["state"] == "open" and shown["suggestion"]["outcome"] == "done"
    assert shown["suggestion"]["note"] == "All published."
    # The user closes, with how it ended; the suggestion is no longer current.
    assert ticket("close", "1", "--yes", "--outcome", "dropped", "--note", "Not needed")[0] == 0
    shown = json.loads(ticket("show", "1", "--json")[1])
    assert shown["suggestion"] is None and shown["outcome"]["value"] == "dropped"
    assert shown["outcome"]["source"] == "cli"


def test_lead_may_add_agents_most_specific_setting_wins(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    assert ticket("new")[0] == 0
    conn = db.connect(locs.database)
    lead = next(lch for lch in repo.active_launches(conn, "demo") if lch.kind == "lead_session")
    t = repo.ticket_by_number(conn, "demo", 1)
    assert t is not None
    # The server's default is on; the project's own "off" comes first, then "server" follows it.
    svc = locs.service_config.read_bytes() if locs.service_config.exists() else b""
    on = b"\n[tickets]\nlead_may_add_agents = true\n"
    paths.write_private_file(locs.service_config, svc + on)
    project = lambda v: cli.invoke(app, ["project", "set", "--lead-may-add-agents", v]).exit_code  # noqa: E731
    assert project("off") == 0
    env = _as_session(lead.id)
    _code, out = as_session(env, "request-agent", "web", "--wait", "0")
    assert out.startswith("pending "), out
    assert ticket("decline", out.split()[1])[0] == 0
    assert project("server") == 0
    assert cfg.load_workspace(locs.workspaces / "demo.toml").tickets.lead_may_add_agents is None
    assert as_session(env, "request-agent", "web")[1] == "joined DE-1-web\n"
    # A member busy in another conversation still waits for the user (FR-020).
    assert ticket("new", "api")[0] == 0
    _code, out = as_session(env, "request-agent", "api", "--wait", "0")
    assert out.startswith("pending "), out
    assert ticket("decline", out.split()[1])[0] == 0
    assert as_session(env, "request-agent", "--status", out.split()[1])[1] == "declined\n"


def test_ticket_and_project_settings(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    assert ticket("new")[0] == 0
    assert ticket("set", "1", "--lead-may-add-agents", "maybe")[0] == 2
    assert ticket("set", "1", "--lead-may-add-agents", "on")[0] == 0
    conn = db.connect(locs.database)
    t = repo.ticket_by_number(conn, "demo", 1)
    assert t is not None and t.lead_may_add is True
    project = lambda *a: cli.invoke(app, ["project", "set", *a]).exit_code  # noqa: E731
    assert project("--folder-limit", "9") == 2
    assert project("--lead-may-add-agents", "on", "--folder-limit", "2") == 0
    saved = cfg.load_workspace(locs.workspaces / "demo.toml")
    assert (saved.tickets.lead_may_add_agents, saved.tickets.folder_limit) == (True, 2)
    # The prefix moves; the old one stays this project's for good (FR-003).
    assert project("--ticket-prefix", "ab") == 0
    assert cfg.load_workspace(locs.workspaces / "demo.toml").ticket_prefix == "AB"
    assert repo.prefix_owner(conn, "DE") == "demo" and repo.prefix_owner(conn, "AB") == "demo"
    code, out = ticket("show", "DE-1")
    assert code == 0 and "AB-1" in out, out  # an old reference still opens it


def test_ticket_close_reopen_archive_and_clear(
    locs: paths.Locations, ws: cfg.Workspace, tmp_path: Path
) -> None:
    """011 FR-040, FR-041: one conversation's threads as one."""
    assert ticket("new", "--with", "web")[0] == 0
    assert ticket("archive", "1")[0] == 4  # running: close it first
    code, out = ticket("close", "1", "--yes")
    assert code == 0 and msg("cli:ticket.closed", ref="DE-1", count=2) in out, out
    shown = json.loads(ticket("show", "1", "--json")[1])
    assert shown["state"] == "closed" and not any(r["running"] for r in shown["roster"])
    assert ticket("new", "api", "--with", "web")[0] == 0  # web is free again
    code, out = ticket("reopen", "1")
    assert code == 0 and json.loads(ticket("show", "1", "--json")[1])["state"] == "open"
    assert not any(r["running"] for r in json.loads(ticket("show", "1", "--json")[1])["roster"])
    # Each thread reports its own outcome (here Claude Code kept no transcript to resume).
    code, out = ticket("reopen", "1", "--resume")
    assert code == 5, out
    lead = msg("cli:ticket.thread_outcome", agent=msg("cli:conv.lead"), outcome="not_resumable")
    assert (
        lead in out
        and msg("cli:ticket.thread_outcome", agent="web", outcome="not_resumable") in out
    )
    assert ticket("close", "2", "--yes")[0] == 0 and ticket("close", "1", "--yes")[0] == 0
    assert ticket("archive", "1")[0] == 0
    assert [t["ref"] for t in json.loads(ticket("list", "--state", "archived", "--json")[1])[
        "tickets"]] == ["DE-1"]  # fmt: skip
    assert ticket("unarchive", "1")[0] == 0
    assert ticket("clear", "1", "--yes")[0] == 0
