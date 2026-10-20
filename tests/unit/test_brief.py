"""The project brief (002 T079; FR-050, FR-052, R8): limits, revisions, immutable snapshots that
are checked before every launch, and nothing written outside Rubban's own folders."""

from __future__ import annotations

import json
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from rubban import paths
from rubban.config import brief
from rubban.store import db, repo

WS = "demo"


@pytest.fixture
def conn(locs: paths.Locations) -> Iterator[sqlite3.Connection]:
    c = db.connect(locs.database)
    yield c
    c.close()


def save(locs: paths.Locations, conn: sqlite3.Connection, text: str) -> int:
    return brief.save_instructions(locs, conn, WS, text,
                                   base_revision=repo.current_brief_revision(conn, WS))  # fmt: skip


def test_instructions_are_capped_at_16_kb(locs: paths.Locations, conn: sqlite3.Connection) -> None:
    assert save(locs, conn, "x" * brief.MAX_INSTRUCTIONS) == 1
    with pytest.raises(brief.BriefError) as exc:
        save(locs, conn, "é" * (brief.MAX_INSTRUCTIONS // 2 + 1))  # bytes, not characters
    assert exc.value.code == "instructions_too_long"
    assert repo.current_brief_revision(conn, WS) == 1  # nothing changed
    assert brief.read(locs, conn, WS).instructions == "x" * brief.MAX_INSTRUCTIONS


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "../x", "a b.md", "ملف.md", "x" * 101])
def test_doc_names_are_refused_unless_plain(
    locs: paths.Locations, conn: sqlite3.Connection, name: str
) -> None:
    with pytest.raises(brief.BriefError) as exc:
        brief.add_doc(locs, conn, WS, name, b"data")
    assert exc.value.code == "bad_name"
    assert not locs.brief_source(WS).exists() or not any(locs.brief_source(WS).rglob("*"))


def test_docs_are_limited_in_number_and_size(
    locs: paths.Locations, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(brief, "MAX_DOCS", 3)
    for i in range(3):
        brief.add_doc(locs, conn, WS, f"d{i}.md", b"x")
    with pytest.raises(brief.BriefError) as exc:
        brief.add_doc(locs, conn, WS, "d3.md", b"x")
    assert exc.value.code == "too_many_docs"
    assert brief.add_doc(locs, conn, WS, "d0.md", b"replaced") == 4  # replacing is fine
    monkeypatch.setattr(brief, "MAX_DOCS_BYTES", 20)
    with pytest.raises(brief.BriefError) as exc:
        brief.add_doc(locs, conn, WS, "d1.md", b"y" * 15)  # 8 + 15 + 1 > 20 in total
    assert exc.value.code == "docs_too_large"
    assert [d.name for d in brief.read(locs, conn, WS).docs] == ["d0.md", "d1.md", "d2.md"]


def test_a_linked_doc_is_never_read(
    locs: paths.Locations, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    brief.add_doc(locs, conn, WS, "real.md", b"ok")
    secret = tmp_path / "secret.txt"
    secret.write_text("not part of any brief")
    (locs.brief_source(WS) / brief.DOCS / "link.md").symlink_to(secret)
    with pytest.raises(brief.BriefError) as exc:
        brief.read(locs, conn, WS)
    assert exc.value.code == "symlink"
    with pytest.raises(brief.BriefError):
        brief.for_launch(locs, conn, WS)


def test_each_save_is_a_new_revision_with_an_immutable_snapshot(
    locs: paths.Locations, conn: sqlite3.Connection
) -> None:
    assert brief.for_launch(locs, conn, WS) is None  # no brief yet: nothing given
    assert save(locs, conn, "# Brief v1") == 1
    brief.add_doc(locs, conn, WS, "glossary.md", b"terms")
    assert save(locs, conn, "# Brief v3") == 3
    one = brief.snapshot_dir(locs, WS, 1)
    assert (one / brief.INSTRUCTIONS).read_text() == "# Brief v1"  # earlier revisions stay
    assert not (one / brief.DOCS).exists()
    manifest = json.loads((brief.snapshot_dir(locs, WS, 3) / brief.MANIFEST).read_text())
    assert manifest["revision"] == 3 and [d["name"] for d in manifest["docs"]] == ["glossary.md"]
    given = brief.for_launch(locs, conn, WS)
    assert given is not None and given.revision == 3
    assert given.instructions == b"# Brief v3" and given.docs == {"glossary.md": b"terms"}
    # Each launch gets its own copy of those verified bytes, in Rubban's state (G008-5).
    out = brief.deliver(locs, WS, "launch-1", given)
    assert out.instructions is not None and out.instructions.read_text() == "# Brief v3"
    assert out.docs is not None and (out.docs / "glossary.md").read_bytes() == b"terms"
    assert out.instructions.is_relative_to(locs.brief_snapshots(WS) / brief.LAUNCH)
    other = brief.deliver(locs, WS, "launch-2", given)
    assert other.docs is not None and other.docs != out.docs


def test_a_concurrent_edit_is_refused(locs: paths.Locations, conn: sqlite3.Connection) -> None:
    save(locs, conn, "first")
    with pytest.raises(brief.BriefError) as exc:
        brief.save_instructions(locs, conn, WS, "from an old editor", base_revision=None)
    assert exc.value.code == "stale_revision"
    assert brief.read(locs, conn, WS).instructions == "first"


@pytest.mark.parametrize("tamper", ["edit", "add", "link", "remove", "manifest_only"])
def test_a_tampered_snapshot_is_rebuilt_before_launch(
    locs: paths.Locations, conn: sqlite3.Connection, tmp_path: Path, tamper: str
) -> None:
    save(locs, conn, "# the brief")
    brief.add_doc(locs, conn, WS, "a.md", b"reference")
    assert brief.for_launch(locs, conn, WS) is not None
    docs = brief.snapshot_dir(locs, WS, 2) / brief.DOCS
    if tamper == "edit":  # a session wrote into the docs it was given (F10)
        (docs / "a.md").write_bytes(b"changed by a session")
    elif tamper == "add":
        (docs / "planted.md").write_bytes(b"planted")
    elif tamper == "link":
        (tmp_path / "x").write_text("x")
        (docs / "a.md").unlink()
        (docs / "a.md").symlink_to(tmp_path / "x")
    elif tamper == "remove":
        (docs.parent / brief.INSTRUCTIONS).unlink()
    else:
        (docs.parent / brief.MANIFEST).write_text("{}")
    again = brief.for_launch(locs, conn, WS)
    assert again is not None and again.revision == 2  # the same revision, rebuilt
    assert again.docs == {"a.md": b"reference"} and again.instructions == b"# the brief"
    assert sorted(p.name for p in docs.iterdir()) == ["a.md"]
    assert (docs / "a.md").read_bytes() == b"reference" and not (docs / "a.md").is_symlink()
    assert (docs.parent / brief.INSTRUCTIONS).read_text() == "# the brief"
    assert json.loads((docs.parent / brief.MANIFEST).read_text())["revision"] == 2


def test_an_edit_made_on_disk_becomes_a_revision(
    locs: paths.Locations, conn: sqlite3.Connection
) -> None:
    save(locs, conn, "old")
    (locs.brief_source(WS) / brief.INSTRUCTIONS).write_text("edited by hand")
    given = brief.for_launch(locs, conn, WS)
    assert given is not None and given.revision == 2
    assert given.instructions == b"edited by hand"


def test_an_emptied_brief_gives_nothing(locs: paths.Locations, conn: sqlite3.Connection) -> None:
    save(locs, conn, "something")
    save(locs, conn, "")
    assert brief.for_launch(locs, conn, WS) is None
    assert repo.current_brief_revision(conn, WS) == 2


def test_remove_doc(locs: paths.Locations, conn: sqlite3.Connection) -> None:
    brief.add_doc(locs, conn, WS, "a.md", b"a")
    assert brief.remove_doc(locs, conn, WS, "a.md") == 2
    with pytest.raises(brief.BriefError) as exc:
        brief.remove_doc(locs, conn, WS, "a.md")
    assert exc.value.code == "unknown_doc"
    assert brief.read(locs, conn, WS).docs == ()


# --- the CLI (T083): rub brief …, rub member set M --brief on|off ---------------------------


def _cli(*args: str, stdin: str | None = None) -> tuple[int, str]:
    from typer.testing import CliRunner

    from rubban.cli import app

    r = CliRunner().invoke(app, list(args), input=stdin)
    return r.exit_code, r.output


@pytest.fixture
def project(locs: paths.Locations, tmp_path: Path) -> Path:
    from rubban.config import models as cfg

    root = tmp_path / "root"
    for m in ("api", "web"):
        (root / m).mkdir(parents=True)
    cfg.save_workspace(locs, cfg.Workspace.model_validate({
        "name": WS, "root": str(root),
        "members": [{"name": "api", "path": str(root / "api")},
                    {"name": "web", "path": str(root / "web")}]}))  # fmt: skip
    return root


def test_cli_edits_the_brief(
    locs: paths.Locations, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del project
    assert _cli("brief", "show")[0] == 0
    code, out = _cli("brief", "edit", "--from", "-", stdin="# Brief\nUse metric units.\n")
    assert code == 0 and "revision 1" in out, out
    editor = tmp_path / "editor.sh"  # an editor that appends a line to the file it is given
    editor.write_text('#!/bin/sh\nprintf "Second line.\\n" >> "$1"\n')
    editor.chmod(0o755)
    monkeypatch.setenv("EDITOR", str(editor))
    monkeypatch.delenv("VISUAL", raising=False)
    assert _cli("brief", "edit")[0] == 0
    doc = tmp_path / "glossary.md"
    doc.write_text("terms")
    assert _cli("brief", "add-doc", str(doc))[0] == 0
    code, out = _cli("brief", "show", "--json")
    shown = json.loads(out)
    assert shown["revision"] == 3 and shown["docs"] == [{"name": "glossary.md", "size": 5}]
    assert shown["instructions"] == "# Brief\nUse metric units.\nSecond line.\n"
    assert str(tmp_path) not in out  # where a document came from is never kept
    assert _cli("brief", "add-doc", str(doc), "--name", "bad name")[0] == 2
    assert _cli("brief", "rm-doc", "glossary.md")[0] == 0
    assert _cli("brief", "rm-doc", "glossary.md")[0] == 2
    assert _cli("brief", "edit", "--from", "-", stdin=shown["instructions"])[1].strip() == (
        "Nothing changed; no new revision.")  # fmt: skip
    assert not list((locs.state / "tmp").iterdir())  # the editor's working copy is gone


def test_cli_ticks_the_brief_per_member(locs: paths.Locations, project: Path) -> None:
    from rubban.config import models as cfg

    del project
    code, out = _cli("member", "set", "api", "--brief", "on")
    assert code == 0, out
    w = cfg.load_workspace(locs.workspaces / f"{WS}.toml")
    assert [(m.name, m.brief) for m in w.members] == [("api", True), ("web", False)]
    assert _cli("member", "set", "api", "--brief", "off")[0] == 0
    assert not cfg.load_workspace(locs.workspaces / f"{WS}.toml").members[0].brief
    assert _cli("member", "set", "api")[0] == 2  # nothing to change
    assert _cli("member", "set", "api", "--brief", "yes")[0] == 2
    assert _cli("member", "set", "nobody", "--brief", "on")[0] == 2


def test_member_edit_never_saves_over_a_change_made_while_it_asked(
    locs: paths.Locations, project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``rub member edit`` asks first, then reads the project again under the config lock: a
    copy opt-in turned off meanwhile (the board, ``member set``) stays off (Constitution II)."""
    from rubban.cli import member as cli_member
    from rubban.config import models as cfg

    del project
    assert _cli("member", "set", "api", "--worktrees", "on")[0] == 0

    def ask_role(current: str | None) -> str:
        del current
        assert _cli("member", "set", "api", "--worktrees", "off")[0] == 0  # while it asks
        return "a new role"

    monkeypatch.setattr(cli_member, "ask_role", ask_role)
    code, out = _cli("member", "edit", "api", stdin="\nn\n")
    assert code == 0, out
    api = cfg.load_workspace(locs.workspaces / f"{WS}.toml").members[0]
    assert (api.role, api.worktrees) == ("a new role", False)


# --- G008 review fixes -----------------------------------------------------------------------


def test_removing_a_doc_never_deletes_through_a_linked_folder(
    locs: paths.Locations, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """G008-1: docs/ linked to a member folder: the member's file of that name survives."""
    member = tmp_path / "member"
    member.mkdir()
    (member / "a.md").write_text("the member's own file")
    brief.add_doc(locs, conn, WS, "keep.md", b"x")
    docs = locs.brief_source(WS) / brief.DOCS
    shutil.rmtree(docs)
    docs.symlink_to(member, target_is_directory=True)
    with pytest.raises(brief.BriefError) as exc:
        brief.remove_doc(locs, conn, WS, "a.md")
    assert exc.value.code == "symlink"
    assert (member / "a.md").read_text() == "the member's own file"


@pytest.mark.parametrize("where", ["config_briefs", "config_project", "state_briefs"])
def test_a_link_above_the_brief_never_leads_a_write_into_a_member(
    locs: paths.Locations, conn: sqlite3.Connection, tmp_path: Path, where: str
) -> None:
    """G008-2: a link anywhere below Rubban's own folders is refused, not followed."""
    member = tmp_path / "member"
    (member / WS).mkdir(parents=True)
    if where == "config_briefs":
        (locs.config / "briefs").symlink_to(member, target_is_directory=True)
    elif where == "config_project":
        (locs.config / "briefs").mkdir()
        (locs.config / "briefs" / WS).symlink_to(member / WS, target_is_directory=True)
    else:
        (locs.state / "briefs").symlink_to(member, target_is_directory=True)
    with pytest.raises(brief.BriefError) as exc:
        save(locs, conn, "# brief")
        brief.add_doc(locs, conn, WS, "a.md", b"x")
    assert exc.value.code == "symlink"
    assert not [p for p in member.rglob("*") if p.is_file()]  # nothing written in the member


def test_a_read_never_pairs_a_revision_with_another_revisions_text(
    locs: paths.Locations, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G008-3: a save that lands while a read is under way waits for it, so the editor never
    gets revision N+1 with revision N's text (which would silently overwrite the save)."""
    import threading
    import time

    save(locs, conn, "v1")
    done = threading.Event()

    def concurrent_save() -> None:
        other = db.connect(locs.database)
        brief.save_instructions(locs, other, WS, "v2", base_revision=1)
        other.close()
        done.set()

    real = repo.latest_brief_revision

    def slow(c: sqlite3.Connection, ws: str) -> repo.BriefRevision | None:
        threading.Thread(target=concurrent_save).start()
        time.sleep(0.3)
        return real(c, ws)

    monkeypatch.setattr(repo, "latest_brief_revision", slow)
    shown = brief.read(locs, conn, WS)
    monkeypatch.setattr(repo, "latest_brief_revision", real)
    assert (shown.revision, shown.instructions) == (1, "v1")
    assert done.wait(5)
    assert (brief.read(locs, conn, WS).revision, brief.read(locs, conn, WS).instructions) == (
        2, "v2")  # fmt: skip
