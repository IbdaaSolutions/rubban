"""init/member/workspace commands write nothing under the root or a member (FR-020, SC-003)."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rubban import paths
from rubban.cli import app
from rubban.config import models as cfg

runner = CliRunner()


def snapshot(*roots: Path) -> dict[str, tuple[str, int]]:
    """Content hash + mtime of every file and directory under the roots."""
    out: dict[str, tuple[str, int]] = {}
    for root in roots:
        for p in sorted([root, *root.rglob("*")]):
            st = p.lstat()
            digest = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir"
            out[str(p)] = (digest, st.st_mtime_ns)
    return out


def make_workspace(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "ws"
    (root / ".git").mkdir(parents=True)
    (root / "CLAUDE.md").write_text("root rules\n")
    api = root / "api"
    (api / ".git").mkdir(parents=True)
    (api / "CLAUDE.md").write_text("api rules\n")
    tools = tmp_path / "elsewhere" / "tools"
    tools.mkdir(parents=True)
    (tools / "CLAUDE.md").write_text("tools\n")
    return root, api, tools


def test_init_member_and_show_write_nothing_in_members(
    tmp_path: Path, locs: paths.Locations
) -> None:
    root, _api, tools = make_workspace(tmp_path)
    before = snapshot(root, tools)

    # Interactive init: pick root (1) and api (2); accept names; no roles, models or commands;
    # keep no inherited files; add no outside folder.
    answers = "1,2\n\n\n\nn\n\n\n\n\nn\n\nn\n"
    r = runner.invoke(app, ["init", str(root), "--name", "demo"], input=answers)
    assert r.exit_code == 0, r.output
    # member add from elsewhere, then rescan, edit, show, rm
    r = runner.invoke(app, ["member", "add", str(tools)], input="\n\n\nn\n\n")
    assert r.exit_code == 0, r.output
    for args, inp in (
        (["member", "rescan"], "\n\n\n"),
        (["member", "edit", "tools"], "a role\n\nn\n"),
        (["workspace", "show"], None),
        (["workspace", "show", "--json"], None),
        (["member", "rm", "tools"], None),
    ):
        r = runner.invoke(app, args, input=inp)
        assert r.exit_code == 0, (args, r.output)

    assert snapshot(root, tools) == before
    assert (locs.workspaces / "demo.toml").is_file()


def test_init_from_file_writes_nothing_in_members(tmp_path: Path, locs: paths.Locations) -> None:
    root, api, _tools = make_workspace(tmp_path)
    src = tmp_path / "filled.toml"
    src.write_text(
        f'schema = 1\nname = "demo"\nroot = "{root}"\n\n[[members]]\nname = "api"\npath = "{api}"\n'
    )
    before = snapshot(root)
    r = runner.invoke(app, ["init", "--from", str(src)])
    assert r.exit_code == 0, r.output
    assert snapshot(root) == before


def test_export_writes_only_the_confirmed_target(tmp_path: Path, locs: paths.Locations) -> None:
    root, api, _tools = make_workspace(tmp_path)
    src = tmp_path / "filled.toml"
    src.write_text(
        f'schema = 1\nname = "demo"\nroot = "{root}"\n\n[[members]]\nname = "api"\npath = "{api}"\n'
    )
    runner.invoke(app, ["init", "--from", str(src)])
    before = snapshot(root)
    r = runner.invoke(app, ["config", "export"], input="n\n")  # decline
    assert r.exit_code != 0
    assert snapshot(root) == before
    out = tmp_path / "exported.toml"
    r = runner.invoke(app, ["config", "export", "--to", str(out)], input="y\n")
    assert r.exit_code == 0, r.output
    assert out.is_file()
    assert snapshot(root) == before


def test_snapshot_detects_a_write_probe(tmp_path: Path) -> None:
    """Known-bad input for R6: the snapshot must notice a single new or changed file."""
    root, _api, _tools = make_workspace(tmp_path)
    before = snapshot(root)
    (root / "api" / "probe.txt").write_text("written by a buggy command\n")
    assert snapshot(root) != before
    before = snapshot(root)
    (root / "CLAUDE.md").write_text("root rules\n")  # same content, new mtime
    assert snapshot(root) != before


@pytest.mark.parametrize("command", [["workspace", "show"], ["user", "list"]])
def test_state_dir_inside_member_is_refused_before_anything_is_created(
    tmp_path: Path, locs: paths.Locations, monkeypatch: pytest.MonkeyPatch, command: list[str]
) -> None:
    """Every command, host-wide ones (users) included: akhiq T090 cycle 4 B2."""
    root, api, _tools = make_workspace(tmp_path)
    src = tmp_path / "filled.toml"
    src.write_text(
        f'schema = 1\nname = "demo"\nroot = "{root}"\n\n[[members]]\nname = "api"\npath = "{api}"\n'
    )
    assert runner.invoke(app, ["init", "--from", str(src)]).exit_code == 0
    before = snapshot(root)
    monkeypatch.setenv("RUBBAN_STATE_DIR", str(api / "new-state"))
    r = runner.invoke(app, command)
    assert r.exit_code == 3, r.output
    assert not (api / "new-state").exists()
    assert snapshot(root) == before


def test_invalid_config_reports_catalogue_error(tmp_path: Path, locs: paths.Locations) -> None:
    bad = tmp_path / "bad.toml"
    bad.write_text(
        'schema = 1\nname = "x"\nroot = "/tmp"\nbogus = 1\n[[members]]\nname = "a"\npath = "/tmp"\n'
    )
    r = runner.invoke(app, ["init", "--from", str(bad)])
    assert r.exit_code == 2
    assert "extra_forbidden" in r.output


def test_a_workspace_name_is_never_a_path(tmp_path: Path, locs: paths.Locations) -> None:
    """akhiq T090 cycle 4: "-w ../elsewhere" must not read a file outside the config folder."""
    outside = locs.config / ".." / "elsewhere.toml"
    outside.write_text('schema = 1\nname = "x"\nroot = "/tmp"\nmembers = []\n')
    r = runner.invoke(app, ["workspace", "show", "-w", "../elsewhere"])
    assert r.exit_code == 2, r.output


def test_init_from_a_file_works_from_any_folder(
    tmp_path: Path, locs: paths.Locations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """akhiq T090 cycle 5: the file names its own root; the folder `rub init --from` is run from
    (here one that contains Rubban's own config folder, like a home folder) is irrelevant."""
    root, api, _tools = make_workspace(tmp_path / "elsewhere")
    src = tmp_path / "filled.toml"
    src.write_text(
        f'schema = 1\nname = "demo"\nroot = "{root}"\n\n[[members]]\nname = "api"\npath = "{api}"\n'
    )
    monkeypatch.chdir(locs.config.parent)
    r = runner.invoke(app, ["init", "--from", str(src)])
    assert r.exit_code == 0, r.output


def test_the_brief_writes_nothing_in_members_or_the_root(  # T082: FR-053, SC-008
    tmp_path: Path, locs: paths.Locations, fake_claude_bin: Path, tmux_socket: str
) -> None:
    from rubban.service import runner as svc

    del fake_claude_bin, tmux_socket
    root, api, _tools = make_workspace(tmp_path)
    src = tmp_path / "filled.toml"
    src.write_text(
        f'schema = 1\nname = "demo"\nroot = "{root}"\n\n[[members]]\nname = "api"\npath = "{api}"\n'
    )
    doc = tmp_path / "glossary.md"
    doc.write_text("terms")
    assert runner.invoke(app, ["init", "--from", str(src)]).exit_code == 0
    before = snapshot(root)
    try:
        for args, inp in (
            (["member", "set", "api", "--brief", "on"], None),
            (["brief", "edit", "--from", "-"], "# Brief\n"),
            (["brief", "add-doc", str(doc)], None),
            (["brief", "rm-doc", "glossary.md"], None),
            (["brief", "add-doc", str(doc)], None),
            (["up", "-w", "demo"], None),  # the lead and api start with the brief (lead copy)
            (["brief", "show"], None),
            (["down", "-w", "demo"], None),
        ):
            r = runner.invoke(app, args, input=inp)
            assert r.exit_code == 0, (args, r.output)
    finally:
        svc.stop(locs)
    assert snapshot(root) == before
    assert (locs.brief_source("demo") / "instructions.md").is_file()
    assert any(locs.brief_snapshots("demo").iterdir())


def test_only_claude_codes_own_copy_appears_and_only_with_the_opt_in(  # T088, Constitution II
    tmp_path: Path, locs: paths.Locations, fake_claude_bin: Path, tmux_socket: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """Without the opt-in nothing starts in a copy and nothing appears; with it, the only new
    path in the member is Claude Code's copy (``.claude/worktrees/<slug>``), which stays after
    stop and archive: Rubban never deletes, cleans or merges it (FR-072)."""
    import json as _json

    from rubban.service import runner as svc

    del fake_claude_bin, tmux_socket
    argv_log = tmp_path / "argv.jsonl"
    monkeypatch.setenv("FAKE_CLAUDE_ARGV_LOG", str(argv_log))
    root, api, _tools = make_workspace(tmp_path)
    src = tmp_path / "filled.toml"
    src.write_text(
        f'schema = 1\nname = "demo"\nroot = "{root}"\n\n[[members]]\nname = "api"\npath = "{api}"\n'
    )
    assert runner.invoke(app, ["init", "--from", str(src)]).exit_code == 0
    before = snapshot(root)
    try:
        r = runner.invoke(app, ["conv", "new", "api", "--worktree", "fix-1", "--yes"])
        assert r.exit_code == 2, r.output  # no opt-in: refused, nothing started
        assert not argv_log.exists()
        assert snapshot(root) == before
        r = runner.invoke(app, ["member", "set", "api", "--worktrees", "on"])
        assert r.exit_code == 0 and ".claude/worktrees" in r.output, r.output  # what it allows
        r = runner.invoke(app, ["conv", "new", "api", "--worktree", "fix-1"], input="n\n")
        assert r.exit_code == 2 and "fix-1" in r.output, r.output  # said where; the user said no
        assert snapshot(root) == before
        r = runner.invoke(app, ["conv", "new", "api", "--worktree", "fix-1", "--yes"])
        assert r.exit_code == 0, r.output
        copy = api / ".claude" / "worktrees" / "fix-1"
        end = time.monotonic() + 8
        while not copy.is_dir() and time.monotonic() < end:
            time.sleep(0.05)
        launched = [_json.loads(x)["argv"] for x in argv_log.read_text().splitlines()]
        assert [a for a in launched[0] if a.startswith("--worktree")] == ["--worktree=fix-1"]
        conv_id = r.output.split("conversation ", 1)[1].split()[0]
        r = runner.invoke(app, ["conv", "stop", conv_id, "--yes"])
        assert r.exit_code == 0 and str(copy) in r.output, r.output  # "the copy is yours"
        r = runner.invoke(app, ["conv", "archive", conv_id])
        assert r.exit_code == 0 and str(copy) in r.output, r.output
    finally:
        runner.invoke(app, ["down", "-w", "demo"])
        svc.stop(locs)
    after = snapshot(root)
    changed = {p for p in set(before) | set(after) if before.get(p) != after.get(p)}
    assert after[str(api)][0] == "dir"
    changed.discard(str(api))  # its listing gained ".claude": a directory's time, no content
    allowed = str(api / ".claude")
    assert changed and all(p == allowed or p.startswith(allowed + "/") for p in changed), changed
    assert all(p.startswith(str(copy)) or p in (allowed, str(api / ".claude" / "worktrees"))
               for p in changed)  # fmt: skip
    assert copy.is_dir()  # still there after stop and archive


def test_session_actions_write_nothing_in_members(  # T031, SC-004, Constitution II
    tmp_path: Path, locs: paths.Locations, ws: cfg.Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every 006 action, through the service: saved prompts, an upload and a message with it,
    Retry, Compact (fake tmux), lock and unlock, and Restart (a real stop and resume of the
    stand-in claude) leave the member folders and the root exactly as they were."""
    from fastapi.testclient import TestClient

    from rubban.launch import conversation
    from rubban.service import auth
    from rubban.service.app import Board, create_app
    from rubban.service.reconcile import Reconciler
    from rubban.store import db, repo
    from tests.contract.conftest import PASSWORD
    from tests.contract.test_composer import PNG, PROMPT, FakeTmux, patch_tmux

    root = Path(ws.root)
    before = snapshot(root)
    conn = db.connect(locs.database)
    auth.create_user(conn, "owner", PASSWORD)
    service = cfg.Service.model_validate({"composer": {"enabled": True}})
    board = Board(conn=conn, locs=locs, service=service)
    monkeypatch.setattr(Board, "claude_version", lambda _self: (2, 1, 306))
    c = TestClient(create_app(board), base_url="http://testserver")
    login = c.post("/api/v1/auth/login", json={"username": "owner", "password": PASSWORD})
    c.headers["x-rubban-csrf"] = login.json()["csrf"]

    def ok(r) -> dict[str, object]:  # type: ignore[no-untyped-def]
        assert r.status_code < 300, r.text
        return r.json() if r.content else {}

    started = ok(c.post("/api/v1/projects/demo/conversations", json={"member": "api"}))
    cid = str(started["conversation"]["id"])  # type: ignore[index]
    end = time.monotonic() + 8
    while not (live := conversation.live_launch(conn, cid)) and time.monotonic() < end:
        time.sleep(0.05)
    Reconciler(conn, "*", locs=locs).tick()
    assert live is not None
    repo.add_observation(conn, launch_id=live.id, source="hook:x", kind="session_started")
    fake = FakeTmux()
    fake.on_enter = PROMPT  # each Enter submits: the box is empty again
    patch_tmux(monkeypatch, fake)

    prompt = ok(c.post("/api/v1/projects/demo/prompts",
                       json={"scope": "member", "member": "api", "label": "Tests",
                             "text": "run the tests"}))  # fmt: skip
    ok(c.get("/api/v1/projects/demo/prompts"))
    ok(c.patch(f"/api/v1/projects/demo/prompts/{prompt['id']}", json={"text": "/compact"}))
    ok(c.delete(f"/api/v1/projects/demo/prompts/{prompt['id']}"))
    up = ok(c.post(f"/api/v1/conversations/{cid}/attachments", params={"name": "shot.png"},
                   content=PNG))  # fmt: skip
    ok(c.post(f"/api/v1/cards/{live.id}/compose", json={"text": "see", "attachments": [up["id"]]}))
    ok(c.post(f"/api/v1/cards/{live.id}/compact"))
    ok(c.post(f"/api/v1/conversations/{cid}/compose", json={"text": "/compact"}))
    repo.add_observation(conn, launch_id=live.id, source="hook:x", kind="prompt_submitted")
    repo.add_observation(conn, launch_id=live.id, source="hook:x", kind="turn_failed",
                         detail={"error": "rate_limit"})  # fmt: skip
    ok(c.post(f"/api/v1/conversations/{cid}/retry"))
    ok(c.post(f"/api/v1/conversations/{cid}/lock"))
    ok(c.post(f"/api/v1/conversations/{cid}/unlock"))
    assert [k for k, _ in fake.events] == ["paste", "enter"] * 4  # each action really typed
    restarted = ok(c.post(f"/api/v1/conversations/{cid}/restart"))
    assert restarted["outcome"] == "restarted"
    from rubban.launch import tmux

    new = repo.get_launch(conn, str(restarted["card"]))
    assert new is not None
    end = time.monotonic() + 8
    while tmux.claude_dead(new.tmux_session, new.tmux_window) and time.monotonic() < end:
        time.sleep(0.05)
    time.sleep(0.5)  # the resumed stand-in has run
    ok(c.post(f"/api/v1/conversations/{cid}/stop"))
    assert snapshot(root) == before


def test_following_files_writes_nothing_in_members(  # 004 T209, Constitution II
    tmp_path: Path, locs: paths.Locations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Detecting the files a reply names, serving them (whole, a range, a download), the text
    preview and Open on this computer (``open`` faked) leave the member folder as it was."""
    import subprocess

    from fastapi.testclient import TestClient

    from rubban.service import files
    from rubban.service.app import create_app
    from rubban.store import repo
    from tests.contract.conftest import make_env
    from tests.contract.test_conversations_api import _member, png

    service = cfg.Service.model_validate({"board": {"open_locally": True}})
    e = make_env(locs, tmp_path, service)
    e.client = TestClient(create_app(e.board), base_url="http://testserver",
                          client=("127.0.0.1", 50000))  # fmt: skip
    member = _member(tmp_path)
    cid = repo.create_conversation(e.board.conn, workspace="demo", member="api",
                                   folder=str(member))  # fmt: skip
    repo.link_launch(e.board.conn, e.launch_id, cid, "s-files")
    repo.add_conversation_message(
        e.board.conn, conversation_id=cid, author="agent",
        text="Made `out/promo.png` and notes/summary.txt, not ../outside.txt or missing.png.",
        max_age_days=None, max_messages=None,
    )  # fmt: skip
    ran: list[list[str]] = []

    def fake_run(argv: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(files.subprocess, "run", fake_run)
    before = snapshot(member)
    csrf = e.login()
    msg = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"][0]
    assert [f["rel"] for f in msg["files"]] == ["out/promo.png", "notes/summary.txt"]
    e.client.get("/api/v1/threads/api")
    q = {"conversation": cid, "path": "out/promo.png"}
    assert e.client.get("/api/v1/files", params=q).content == png()
    assert (
        e.client.get("/api/v1/files", params=q, headers={"range": "bytes=0-7"}).status_code == 206
    )
    assert e.client.get("/api/v1/files", params={**q, "download": "1"}).status_code == 200
    preview = {"conversation": cid, "path": "notes/summary.txt", "preview": "1"}
    assert e.client.get("/api/v1/files", params=preview).status_code == 200
    r = e.client.post("/api/v1/files/open", json=q, headers={"x-rubban-csrf": csrf})
    assert r.status_code == 202 and len(ran) == 1
    assert snapshot(member) == before


def test_workbench_routes_write_nothing_in_members(  # 007 SC-003, review W1, Constitution II
    tmp_path: Path, locs: paths.Locations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every 007 route with its tool on: the files list, notes added, listed, edited, deleted
    and sent (fake tmux), a mark, the memory list and each file's content, PRs (a stand-in
    gh) and the partner open (fake tmux) leave the member folder and the root as they were."""
    from fastapi.testclient import TestClient

    from rubban.launch import resumable
    from rubban.service import prs
    from rubban.service.app import create_app
    from rubban.service.terminal import TerminalProxy
    from rubban.store import repo
    from tests.contract.conftest import make_env
    from tests.contract.test_composer import FakeTmux as ComposerTmux
    from tests.contract.test_composer import patch_tmux
    from tests.contract.test_conversations_api import _member
    from tests.contract.test_projects_api import TOOLS, _fake_gh, _set_tools
    from tests.contract.test_projects_api import FakeTmux as PartnerTmux

    monkeypatch.setenv("SHELL", "/bin/sh")
    partner_tmux = PartnerTmux().install(monkeypatch)
    typed = ComposerTmux()
    patch_tmux(monkeypatch, typed)  # after the partner's fake: the composer types, nothing else
    service = cfg.Service.model_validate({"composer": {"enabled": True},
                                          "terminal": {"enabled": True}})  # fmt: skip
    e = make_env(locs, tmp_path, service)
    e.board.terminal = TerminalProxy(locs.runtime, 15)
    e.client = TestClient(create_app(e.board), base_url="http://testserver")
    exe, gh_log = _fake_gh(tmp_path)
    e.board.prs = prs.Prs(str(exe))
    member = _member(tmp_path)
    (member / ".claude").mkdir()
    for rel in ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md", "AGENTS.md"):
        (member / rel).write_text(f"{rel}\n")
    memory = tmp_path / "claude-config" / "projects" / resumable.encoded(member) / "memory"
    memory.mkdir(parents=True)
    (memory / "MEMORY.md").write_text("- [Role](role.md)\n")
    _set_tools(locs, **dict.fromkeys(TOOLS, True))
    cid = repo.create_conversation(e.board.conn, workspace="demo", member="api",
                                   folder=str(member), claude_session_id="s-api",
                                   bound_source="hook")  # fmt: skip
    repo.link_launch(e.board.conn, e.launch_id, cid, "s-api")
    repo.add_conversation_message(e.board.conn, conversation_id=cid, author="agent",
                                  text="Made `out/promo.png`.", max_age_days=None,
                                  max_messages=None)  # fmt: skip
    repo.add_observation(e.board.conn, launch_id=e.launch_id, source="hook:x",
                         kind="session_started")  # fmt: skip
    root = tmp_path / "ws"
    before = snapshot(root)
    h = {"x-rubban-csrf": e.login()}

    def ok(r) -> dict[str, object]:  # type: ignore[no-untyped-def]
        assert r.status_code < 300, (r.request.url, r.text)
        return r.json() if r.content else {}

    ok(e.client.get(f"/api/v1/conversations/{cid}"))  # serving the reply records the version
    files = ok(e.client.get(f"/api/v1/conversations/{cid}/files"))["files"]
    vid = files[0]["versions"][0]["id"]  # type: ignore[index]
    body = {"version_id": vid, "kind": "image", "x_pct": 10, "y_pct": 20, "text": "smaller"}
    first = ok(e.client.post(f"/api/v1/conversations/{cid}/notes", json=body, headers=h))
    nid = first["note"]["id"]  # type: ignore[index]
    ok(e.client.get(f"/api/v1/conversations/{cid}/notes"))
    ok(e.client.patch(f"/api/v1/notes/{nid}", json={"text": "much smaller"}, headers=h))
    ok(e.client.delete(f"/api/v1/notes/{nid}", headers=h))
    ok(e.client.post(f"/api/v1/conversations/{cid}/notes", json=body, headers=h))
    sent = ok(e.client.post(f"/api/v1/conversations/{cid}/notes/send",
                            json={"version_id": vid}, headers=h))  # fmt: skip
    assert sent == {"outcome": "delivered", "sent": 1} and typed.kinds() == ["paste", "enter"]
    ok(e.client.put(f"/api/v1/conversations/{cid}/marks",
                    json={"version_id": vid, "mark": "approved"}, headers=h))  # fmt: skip
    url = "/api/v1/projects/demo/members/api"
    listed = ok(e.client.get(f"{url}/memory"))["files"]
    assert len(listed) == 5  # type: ignore[arg-type]
    for f in listed:  # type: ignore[attr-defined]
        ok(e.client.get(f"{url}/memory/{f['id']}"))
    assert ok(e.client.get(f"{url}/prs"))["prs"] == []
    assert gh_log.exists()  # gh really ran, in the member's folder
    ok(e.client.post(f"{url}/partner", headers=h))
    assert partner_tmux.created()  # a shell was opened
    assert snapshot(root) == before


def _manage_everything(locs: paths.Locations, tmp_path: Path) -> tuple[Path, ...]:
    """A project, and every 012 project-file change through ``service.manage``; returns the
    trees that must stay as they were: the root, its members, the folders added and moved to,
    and the lead's chosen folder."""
    root, api, tools = make_workspace(tmp_path)
    moved = tmp_path / "moved" / "tools"
    moved.mkdir(parents=True)
    (moved / "AGENTS.md").write_text("moved\n")
    lead = tmp_path / "lead-here"
    lead.mkdir()
    (lead / "CLAUDE.md").write_text("lead\n")
    cfg.save_workspace(locs, cfg.Workspace.model_validate({
        "name": "demo", "root": str(root), "lead": {"enabled": False},
        "members": [{"name": "api", "path": str(api)}],
    }))  # fmt: skip
    return root, tools, moved, lead


def _run_manage(locs: paths.Locations, tools: Path, moved: Path, lead: Path) -> None:
    from rubban.service import manage

    manage.add_member(locs, "demo", {"name": "tools", "path": str(tools)}, source="board")
    manage.edit_member(locs, "demo", "tools", {"role": "Tools", "brief": True}, source="board")
    manage.relocate_member(locs, "demo", "tools", moved, source="board")
    manage.rename_member(locs, "demo", "tools", "kit", source="board")
    manage.archive_member(locs, "demo", "kit", source="board")
    manage.restore_member(locs, "demo", "kit", source="board")
    manage.set_lead(locs, "demo", enabled=True, folder=lead, source="board")
    manage.set_lead(locs, "demo", inherit=[lead / "CLAUDE.md"], source="board")
    manage.remove_member(locs, "demo", "kit", source="board")
    manage.set_lead(locs, "demo", folder=None, source="board")


def test_project_changes_write_nothing_in_members_or_the_lead_folder(  # 012 review W3
    tmp_path: Path, locs: paths.Locations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Adding, editing, moving, renaming, archiving, restoring and removing an agent, and
    choosing the lead's folder, change only Rubban's own files (Constitution II)."""
    monkeypatch.setenv("RUBBAN_TMUX_SOCKET", f"rubban-none-{time.monotonic_ns()}")
    trees = _manage_everything(locs, tmp_path)
    before = snapshot(*trees)
    _run_manage(locs, *trees[1:])
    assert snapshot(*trees) == before
    saved = cfg.load_workspace(locs.workspaces / "demo.toml")
    assert [m.name for m in saved.members] == ["api"] and saved.lead.folder is None


def test_project_changes_snapshot_catches_a_planted_write(  # 012 review W3: R6 can fail
    tmp_path: Path, locs: paths.Locations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Known-bad input: one change that writes into the member it moves is caught."""
    from rubban.service import manage

    monkeypatch.setenv("RUBBAN_TMUX_SOCKET", f"rubban-none-{time.monotonic_ns()}")
    trees = _manage_everything(locs, tmp_path)
    before = snapshot(*trees)
    real = manage._step  # pyright: ignore[reportPrivateUsage]

    def planted(name: str) -> None:
        real(name)
        if name == "db":
            (trees[2] / "rename-note.txt").write_text("written by a buggy rename\n")

    monkeypatch.setattr(manage, "_step", planted)
    _run_manage(locs, *trees[1:])
    assert snapshot(*trees) != before
