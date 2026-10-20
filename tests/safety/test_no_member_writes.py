"""init/member/workspace commands write nothing under the root or a member (FR-020, SC-003)."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from rubban import paths
from rubban.cli import app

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
            (["up"], None),  # the lead and api start with the brief (snapshot, lead copy)
            (["brief", "show"], None),
            (["down"], None),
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
        runner.invoke(app, ["down"])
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
