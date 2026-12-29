"""Spaces (002 T085; FR-060 to FR-062): validation of ``spaces.toml``, ordered changes made under
one lock, deleting a space never touches a project, and projects in one space share nothing."""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from rubban import paths
from rubban.config import brief, spaces
from rubban.config import models as cfg
from rubban.store import db, repo


def write(locs: paths.Locations, text: str) -> None:
    (locs.config / spaces.FILE).write_text(text)


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ('[[space]]\nname = "Bad Name"\ntitle = "x"\n', "bad_slug"),
        ('[[space]]\nname = "-x"\ntitle = "x"\n', "bad_slug"),
        ('[[space]]\nname = "a"\ntitle = "' + "t" * 61 + '"\n', "title_too_long"),
        ('[[space]]\nname = "a"\ntitle = "x"\n[[space]]\nname = "a"\ntitle = "y"\n',
         "space_exists"),
        ('[[space]]\nname = "a"\ntitle = "x"\nprojects = ["p"]\n'
         '[[space]]\nname = "b"\ntitle = "y"\nprojects = ["p"]\n', "project_in_two_spaces"),
        ('[[space]]\nname = "a"\ntitle = "x"\ncolour = "red"\n', "spaces_invalid"),
        ("not toml [", "spaces_invalid"),
    ],
)  # fmt: skip
def test_the_file_is_validated(locs: paths.Locations, text: str, code: str) -> None:
    write(locs, text)
    with pytest.raises(spaces.SpacesError) as exc:
        spaces.load(locs)
    assert exc.value.code == code


def test_no_file_means_no_spaces_and_unknown_projects_stay_as_missing(
    locs: paths.Locations,
) -> None:
    assert spaces.load(locs) == []
    write(locs, '[[space]]\nname = "client-work"\ntitle = "Client work"\n'
                'projects = ["harbour", "gone"]\n')  # fmt: skip
    loaded = spaces.load(locs)
    assert spaces.view(loaded, ["atlas", "harbour"]) == {
        "spaces": [{"name": "client-work", "title": "Client work", "projects": ["harbour"],
                    "missing": ["gone"]}],
        "unassigned": ["atlas"],
    }  # fmt: skip
    assert spaces.ordered(loaded, ["atlas", "harbour"]) == ["harbour", "atlas"]
    assert spaces.space_of(loaded, "harbour") == "client-work"
    assert spaces.space_of(loaded, "atlas") is None


def test_changes_keep_order_and_one_space_per_project(locs: paths.Locations) -> None:
    spaces.add(locs, "personal", "Personal")
    spaces.add(locs, "work", "عمل العملاء")  # shown as written
    spaces.set_projects(locs, "personal", ["a", "b", "a"])
    spaces.set_projects(locs, "work", ["b", "c"])  # b leaves "personal"
    spaces.move(locs, "a", "work")
    spaces.update(locs, "work", position=0, title="Client work")
    got = [(s.name, s.title, s.projects) for s in spaces.load(locs)]
    assert got == [("work", "Client work", ["b", "c", "a"]), ("personal", "Personal", [])]
    spaces.move(locs, "c", None)
    assert spaces.load(locs)[0].projects == ["b", "a"]
    for call, code in (
        (lambda: spaces.add(locs, "work"), "space_exists"),
        (lambda: spaces.add(locs, "No Good"), "bad_slug"),
        (lambda: spaces.add(locs, "long", "x" * 61), "title_too_long"),
        (lambda: spaces.update(locs, "nope", title="x"), "unknown_space"),
        (lambda: spaces.update(locs, "work", position=5), "bad_request"),
        (lambda: spaces.move(locs, "a", "nope"), "unknown_space"),
    ):
        with pytest.raises(spaces.SpacesError) as exc:
            call()
        assert exc.value.code == code
    assert [s.name for s in spaces.load(locs)] == ["work", "personal"]  # nothing half-changed


def _tree(folder: Path) -> dict[str, str]:
    return {
        str(p): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.rglob("*")) if p.is_file()
    }  # fmt: skip


@pytest.fixture
def two_projects(locs: paths.Locations, tmp_path: Path) -> Iterator[sqlite3.Connection]:
    for name in ("harbour", "atlas"):
        root = tmp_path / name
        (root / "app").mkdir(parents=True)
        cfg.save_workspace(locs, cfg.Workspace.model_validate({
            "name": name, "root": str(root),
            "members": [{"name": "app", "path": str(root / "app"), "brief": True}]}))  # fmt: skip
    conn = db.connect(locs.database)
    yield conn
    conn.close()


def test_deleting_a_space_never_touches_a_project(
    locs: paths.Locations, two_projects: sqlite3.Connection, tmp_path: Path
) -> None:
    del two_projects
    spaces.add(locs, "work", "Work")
    spaces.set_projects(locs, "work", ["harbour", "atlas"])
    before = _tree(locs.workspaces) | _tree(tmp_path / "harbour") | _tree(tmp_path / "atlas")
    spaces.remove(locs, "work")
    after = _tree(locs.workspaces) | _tree(tmp_path / "harbour") | _tree(tmp_path / "atlas")
    assert after == before
    assert spaces.load(locs) == [] and sorted(cfg.list_workspaces(locs)) == ["atlas", "harbour"]


def test_projects_in_one_space_share_nothing(
    locs: paths.Locations, two_projects: sqlite3.Connection
) -> None:
    """FR-062: one space, two projects: a brief, a record and a launch setting stay with their
    own project."""
    conn = two_projects
    spaces.add(locs, "work", "Work")
    spaces.set_projects(locs, "work", ["harbour", "atlas"])
    brief.save_instructions(locs, conn, "harbour", "harbour only", base_revision=None)
    assert brief.for_launch(locs, conn, "atlas") is None
    cid = repo.create_conversation(conn, workspace="harbour", member="app", folder="/h")
    repo.add_conversation_message(conn, conversation_id=cid, author="agent", text="harbour",
                                  max_age_days=None, max_messages=None)  # fmt: skip
    assert repo.list_conversations(conn, workspaces=["atlas"]).items == []
    h = cfg.load_workspace(locs.workspaces / "harbour.toml")
    off = cfg.BoardCfg(start_conversations=False)
    cfg.save_workspace(locs, h.model_copy(update={"board": off}))
    assert cfg.load_workspace(locs.workspaces / "atlas.toml").board.start_conversations is True


def test_a_linked_spaces_file_is_never_read_or_written(
    locs: paths.Locations, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "elsewhere.toml"
    elsewhere.write_text('[[space]]\nname = "x"\ntitle = "x"\n')
    (locs.config / spaces.FILE).symlink_to(elsewhere)
    with pytest.raises(spaces.SpacesError) as exc:
        spaces.load(locs)
    assert exc.value.code == "spaces_invalid"
    with pytest.raises(spaces.SpacesError):
        spaces.add(locs, "y", "y")
    assert elsewhere.read_text() == '[[space]]\nname = "x"\ntitle = "x"\n'


# --- the CLI (T086): rub space …, and `rub project list` names each project's space ------------


def _cli(*args: str) -> tuple[int, str]:
    from typer.testing import CliRunner

    from rubban.cli import app

    r = CliRunner().invoke(app, list(args))
    return r.exit_code, r.output


def test_cli_manages_spaces(locs: paths.Locations, two_projects: sqlite3.Connection) -> None:
    import json

    del two_projects
    assert _cli("space", "add", "work", "--title", "Client work")[0] == 0
    assert _cli("space", "add", "work")[0] == 4  # exists
    assert _cli("space", "add", "Bad")[0] == 2
    assert _cli("space", "move", "harbour", "work")[0] == 0
    assert _cli("space", "move", "nope", "work")[0] == 2
    assert _cli("space", "move", "atlas")[0] == 2  # a space or --none
    assert _cli("space", "rename", "work", "Work")[0] == 0
    code, out = _cli("space", "list", "--json")
    assert code == 0 and json.loads(out) == {
        "spaces": [{"name": "work", "title": "Work", "projects": ["harbour"], "missing": []}],
        "unassigned": ["atlas"],
    }  # fmt: skip
    code, out = _cli("project", "list", "--json")
    assert [(p["project"], p["space"]) for p in json.loads(out)["projects"]] == [
        ("harbour", "work"), ("atlas", None)]  # grouped by space, unassigned last  # fmt: skip
    assert _cli("space", "move", "harbour", "--none")[0] == 0
    spaces.move(locs, "gone", "work")  # a removed project's name, left in its space
    assert _cli("space", "move", "gone", "work")[0] == 2  # never placed as a project
    assert _cli("space", "move", "gone", "--none")[0] == 0  # but it can be taken out
    assert spaces.load(locs)[0].projects == []
    assert _cli("space", "move", "gone", "--none")[0] == 2  # once out, it is unknown again
    assert _cli("space", "rm", "work")[0] == 0
    assert _cli("space", "rm", "work")[0] == 2
    code, out = _cli("space", "list")
    assert code == 0 and "atlas" in out and "harbour" in out
    assert sorted(cfg.list_workspaces(locs)) == ["atlas", "harbour"]


def test_an_edit_that_would_outgrow_the_file_is_refused_and_nothing_breaks(
    locs: paths.Locations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G009: never save a file the next read would refuse (every later edit would then fail)."""
    monkeypatch.setattr(spaces, "_MAX_BYTES", 200)
    spaces.add(locs, "a", "A")
    before = (locs.config / spaces.FILE).read_bytes()
    with pytest.raises(spaces.SpacesError) as exc:
        spaces.add(locs, "b", "B" * 60)
        spaces.add(locs, "c", "C" * 60)
        spaces.add(locs, "d", "D" * 60)
    assert exc.value.code == "spaces_too_large"
    assert len((locs.config / spaces.FILE).read_bytes()) <= 200
    assert spaces.load(locs)  # still readable, still editable
    spaces.remove(locs, "a")
    assert before != (locs.config / spaces.FILE).read_bytes()


def test_the_revision_changes_with_any_edit(locs: paths.Locations) -> None:
    assert spaces.revision(locs) is None
    spaces.add(locs, "a", "A")
    first = spaces.revision(locs)
    spaces.update(locs, "a", title="Renamed")  # no summary shows this; the revision does
    assert first is not None and spaces.revision(locs) not in (None, first)
