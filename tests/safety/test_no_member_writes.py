"""init/member/workspace commands write nothing under the root or a member (FR-020, SC-003)."""

from __future__ import annotations

import hashlib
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
