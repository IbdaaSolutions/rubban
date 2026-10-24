from __future__ import annotations

import contextlib
import os
import re
import shutil
import time
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest

from rubban import paths
from rubban.config import models as cfg
from rubban.discovery import candidates as c
from rubban.discovery import overlaps as ov


def _tree(root: Path) -> None:
    """A workspace like the spec's example: nested repos, loose files, a root that is a repo."""
    (root / ".git").mkdir(parents=True)
    (root / "CLAUDE.md").write_text("root rules\n")
    (root / "notes.md").write_text("handover\n")
    (root / "Logo").mkdir()
    (root / "Logo" / "logo.png").write_bytes(b"png")
    for repo in ("app", "site.com", "infra"):
        (root / repo / ".git").mkdir(parents=True)
    (root / "app" / ".specify").mkdir()
    (root / "infra" / "AGENTS.md").write_text("x\n")
    (root / "docs-only").mkdir()
    (root / "docs-only" / "CLAUDE.md").write_text("x\n")
    (root / "app" / "node_modules" / "dep" / ".git").mkdir(parents=True)
    (root / "app" / "a" / "b" / "c" / "deep" / ".git").mkdir(parents=True)


def test_candidates_and_reasons(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    _tree(root)
    found = {p.path.relative_to(root.resolve()).as_posix(): p for p in c.discover(root)}
    assert set(found) == {".", "app", "site.com", "infra", "docs-only"}
    assert found["."].signals == ("git", "claude_md")
    assert found["app"].signals == ("git", "specify")
    assert found["infra"].signals == ("git", "agents_md")
    assert found["docs-only"].signals == ("claude_md",)


def test_loose_files_vendor_and_too_deep_are_not_offered(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    _tree(root)
    rels = {p.path.relative_to(root.resolve()).as_posix() for p in c.discover(root)}
    assert "Logo" not in rels
    assert not any("node_modules" in r for r in rels)
    assert "app/a/b/c/deep" not in rels  # depth limit 3


def test_git_file_counts_as_repo(tmp_path: Path) -> None:
    (tmp_path / "wt").mkdir()
    (tmp_path / "wt" / ".git").write_text("gitdir: /elsewhere\n")
    assert c.signals_for(tmp_path / "wt") == ("git",)


def test_names_are_slugs_unique_and_never_lead(tmp_path: Path) -> None:
    assert c.slugify("site.com") == "site-com"
    assert c.slugify("Shop_App") == "shop-app"
    assert c.slugify("???") == "member"
    assert c.unique_names(["api", "api", "lead"]) == ["api", "api-2", "lead-2"]


def test_discovery_writes_nothing(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    _tree(root)
    before = sorted((p.as_posix(), p.stat().st_mtime_ns) for p in root.rglob("*"))
    c.discover(root)
    after = sorted((p.as_posix(), p.stat().st_mtime_ns) for p in root.rglob("*"))
    assert before == after


def test_module_folders_inside_a_repo_are_folded_under_it(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    _tree(root)
    (root / "app" / "backend").mkdir()
    (root / "app" / "backend" / "CLAUDE.md").write_text("x\n")
    (root / "app" / "nested-repo" / ".git").mkdir(parents=True)
    found = {p.path.relative_to(root.resolve()).as_posix(): p for p in c.discover(root)}
    assert found["app/backend"].inside == (root / "app").resolve()  # a module of app
    assert found["app/nested-repo"].inside is None  # its own repository: always listed
    assert found["docs-only"].inside is None  # plain folders under the root stay listed
    assert found["app"].inside is None and found["."].inside is None


# --- 012 T015: scanning safely (research R7; FR-005, FR-005a, FR-006; SC-005, SC-010) ---------


class _Spy:
    """Records every path ``os.open``, ``os.scandir``, ``os.stat``, ``os.lstat``, ``os.readlink``
    and ``os.listdir`` are asked about, descriptors mapped back to the folder they were opened
    on, so a test can say which folders a scan looked at."""

    def __init__(self) -> None:
        self.fds: dict[int, str] = {}
        self.touched: list[str] = []
        self.opened: list[str] = []  # opened, listed or stat-ed: not only a link read

    def _where(self, p: object, dir_fd: int | None = None) -> str:
        if isinstance(p, int):
            return self.fds.get(p, f"<fd {p}>")
        s = os.fsdecode(os.fspath(cast("str | os.PathLike[str]", p)))
        if dir_fd is not None and not os.path.isabs(s):
            return os.path.join(self.fds.get(dir_fd, "<unknown fd>"), s)
        return os.path.abspath(s)

    @contextlib.contextmanager
    def watching(self, monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
        real_open, real_scandir, real_stat = os.open, os.scandir, os.stat
        real_lstat, real_readlink, real_listdir = os.lstat, os.readlink, os.listdir

        def spy_open(path: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None) -> int:
            where = self._where(path, dir_fd)
            self.touched.append(where)
            self.opened.append(where)
            fd = real_open(path, flags, mode, dir_fd=dir_fd)
            self.fds[fd] = where
            return fd

        def spy_scandir(path: Any = ".") -> Any:
            self.touched.append(self._where(path))
            self.opened.append(self._where(path))
            return real_scandir(path)

        def spy_stat(path: Any, *, dir_fd: int | None = None, follow_symlinks: bool = True) -> Any:
            self.touched.append(self._where(path, dir_fd))
            self.opened.append(self._where(path, dir_fd))
            return real_stat(path, dir_fd=dir_fd, follow_symlinks=follow_symlinks)

        def spy_lstat(path: Any, *, dir_fd: int | None = None) -> Any:
            self.touched.append(self._where(path, dir_fd))
            return real_lstat(path, dir_fd=dir_fd)

        def spy_readlink(path: Any, *, dir_fd: int | None = None) -> Any:
            self.touched.append(self._where(path, dir_fd))
            return real_readlink(path, dir_fd=dir_fd)

        def spy_listdir(path: Any = ".") -> list[Any]:
            self.touched.append(self._where(path))
            self.opened.append(self._where(path))
            return cast("list[Any]", real_listdir(path))

        with monkeypatch.context() as m:
            m.setattr(os, "open", spy_open)
            m.setattr(os, "scandir", spy_scandir)
            m.setattr(os, "stat", spy_stat)
            m.setattr(os, "lstat", spy_lstat)
            m.setattr(os, "readlink", spy_readlink)
            m.setattr(os, "listdir", spy_listdir)
            yield

    def inside(self, folders: list[Path]) -> list[str]:
        """Touched paths that are, or lie under, one of ``folders``."""
        roots = [str(f).casefold() for f in folders]
        return [
            t
            for t in self.touched
            if any(t.casefold() == r or t.casefold().startswith(r + os.sep) for r in roots)
        ]

    def entered(self, folders: list[Path]) -> list[str]:
        """``inside``, less the link reads (``lstat``, ``readlink``) of exactly one of
        ``folders``: the skip set reads where a credential folder that is a link points
        (review E1), without opening, listing or following it."""
        exact = {str(f).casefold() for f in folders}
        return [t for t in self.inside(folders) if t in self.opened or t.casefold() not in exact]


def _not_vendor(name: str) -> bool:
    """``_enterable`` without the hidden-folder rule."""
    return name not in c.SKIP_DIRS


def _never(self: c.SkipSet, path: str | Path) -> bool:
    """``SkipSet.hit`` with nothing skipped."""
    del self, path
    return False


def _fixture_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, list[Path]]:
    """A home folder holding Claude Code's and SSH's credential folders, a cloud one, a keychain,
    a Claude config folder named by ``CLAUDE_CONFIG_DIR`` and Rubban's own state folder, each
    with something a scan would otherwise report; and one real project."""
    home = tmp_path.resolve() / "home"
    secret: list[Path] = []
    for folder, name in (
        (".ssh", "id_ed25519"),
        (".claude", ".credentials.json"),
        (".aws", "credentials"),
        ("Library/Keychains", "login.keychain-db"),
        ("claude-config", ".credentials.json"),
        ("rubban-state", "rubban.sqlite"),
    ):
        (home / folder / "inner" / ".git").mkdir(parents=True)
        (home / folder / name).write_text("never read\n")
        (home / folder / "CLAUDE.md").write_text("never read\n")
        secret.append(home / folder)
    (home / "code" / "app" / ".git").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / "claude-config"))
    monkeypatch.setenv("RUBBAN_CONFIG_DIR", str(tmp_path / "rubban-config"))
    monkeypatch.setenv("RUBBAN_STATE_DIR", str(home / "rubban-state"))
    monkeypatch.setenv("RUBBAN_RUNTIME_DIR", str(tmp_path / "rubban-runtime"))
    return home, secret


def test_sc010_a_scan_never_opens_credential_or_rubban_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home, secret = _fixture_home(tmp_path, monkeypatch)
    spy = _Spy()
    with spy.watching(monkeypatch):
        result = c.scan(home)
    assert spy.touched, "the spy saw the scan"
    assert spy.entered(secret) == []
    assert [x.path for x in result.candidates] == [home / "code" / "app"]
    # Nor through a non-hidden name: the skip set, not only the hidden-folder rule, keeps the
    # keychain, the CLAUDE_CONFIG_DIR folder and Rubban's state folder out.
    monkeypatch.setattr(c, "_enterable", _not_vendor)
    with spy.watching(monkeypatch):
        c.scan(home)
        c.browse(home)
        assert c.signals_for(home / ".ssh") == ()
        assert c.scan(home / ".claude").candidates == ()
    assert spy.entered(secret) == []
    # Review E1: a credential folder that is itself a link (``~/.ssh -> <keys>/ssh``) keeps its
    # target out of a scan of the folder holding it, where the target has a plain name.
    keys = tmp_path.resolve() / "keys"
    (keys / "ssh" / "inner" / ".git").mkdir(parents=True)
    (keys / "ssh" / "id_ed25519").write_text("never read\n")
    (keys / "ssh" / "CLAUDE.md").write_text("never read\n")
    (keys / "tools" / ".git").mkdir(parents=True)
    shutil.rmtree(home / ".ssh")
    (home / ".ssh").symlink_to(keys / "ssh", target_is_directory=True)
    linked = _Spy()
    with linked.watching(monkeypatch):
        found = c.scan(keys)
        listed = c.browse(keys)
        direct = (c.signals_for(keys / "ssh"), c.scan(keys / "ssh").candidates)
    assert linked.touched, "the spy saw the scan"
    assert linked.entered([keys / "ssh"]) == []
    assert direct == ((), ())
    assert [x.path for x in found.candidates] == [keys / "tools"]
    assert [e.name for e in listed.entries] == ["tools"]


def test_sc010_spy_catches_a_planted_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The spy above is shown to see what it guards against: with the skip set and the hidden
    rule removed the same scan enters every one of those folders."""
    home, secret = _fixture_home(tmp_path, monkeypatch)
    monkeypatch.setattr(c, "_enterable", _not_vendor)
    monkeypatch.setattr(c.SkipSet, "hit", _never)
    spy = _Spy()
    with spy.watching(monkeypatch):
        c.scan(home)
    entered = {Path(t) for t in spy.inside(secret)}
    assert all(any(t == s or t.is_relative_to(s) for t in entered) for s in secret)


def test_a_folder_swapped_for_a_link_after_the_check_is_not_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path.resolve() / "ws"
    (root / "victim").mkdir(parents=True)
    (root / "kept" / ".git").mkdir(parents=True)
    outside = tmp_path.resolve() / "outside"
    (outside / "secret-repo" / ".git").mkdir(parents=True)
    (outside / "CLAUDE.md").write_text("x\n")
    swapped: list[str] = []

    def swap(parent: Path, name: str) -> None:
        if name == "victim":
            (parent / name).rmdir()
            (parent / name).symlink_to(outside, target_is_directory=True)
            swapped.append(name)

    monkeypatch.setattr(c, "_before_open", swap)
    result = c.scan(root)
    assert swapped == ["victim"]
    assert [x.path for x in result.candidates] == [root / "kept"]
    assert result.entries == ()


def test_sc005_ten_thousand_folders_stop_early_within_three_seconds(tmp_path: Path) -> None:
    root = tmp_path / "big"
    root.mkdir()
    for i in range(100):
        os.mkdir(root / f"d{i:03}")
        for j in range(100):
            os.mkdir(root / f"d{i:03}" / f"e{j:03}")
    started = time.monotonic()
    result = c.scan(root)
    assert time.monotonic() - started < 3.0
    assert result.status == "stopped_early"
    assert result.bound in ("count", "time")  # count unless the machine is starved


def test_bounds_depth_count_and_time_each_stop_early(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    (root / "a" / "b" / "c" / ".git").mkdir(parents=True)
    for n in ("p", "q", "r", "s"):
        (root / n / ".git").mkdir(parents=True)
    deep = c.scan(root, max_depth=2)
    assert (deep.status, deep.bound) == ("stopped_early", "depth")
    assert "a/b/c" not in {x.path.relative_to(root.resolve()).as_posix() for x in deep.candidates}
    whole = c.scan(root)
    assert (whole.status, whole.bound) == ("complete", None)
    assert len(whole.candidates) == 5

    few = c.scan(root, max_dirs=3)  # the root, a, a/b
    assert (few.status, few.bound) == ("stopped_early", "count")
    assert few.candidates == ()

    ticks = iter(range(100))
    slow = c.scan(root, time_limit=2.5, clock=lambda: float(next(ticks)))
    assert (slow.status, slow.bound) == ("stopped_early", "time")
    assert len(slow.candidates) < len(whole.candidates)


def test_refused_and_missing_folders_are_entries_never_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path.resolve() / "ws"
    (root / "locked" / ".git").mkdir(parents=True)
    (root / "gone").mkdir()
    (root / "ok" / ".git").mkdir(parents=True)

    def vanish(parent: Path, name: str) -> None:
        if name == "gone":
            (parent / name).rmdir()

    monkeypatch.setattr(c, "_before_open", vanish)
    (root / "locked").chmod(0)
    try:
        result = c.scan(root)
        assert c.scan(root / "locked").entries == (c.Entry(root / "locked", "refused"),)
        listed = c.browse(root)
    finally:
        (root / "locked").chmod(0o700)
    assert set(result.entries) == {
        c.Entry(root / "locked", "refused"),
        c.Entry(root / "gone", "missing"),
    }
    assert [x.path for x in result.candidates] == [root / "ok"]
    assert {(e.name, e.state) for e in listed.entries} == {("locked", "refused"), ("ok", "present")}
    assert c.scan(root / "nowhere").entries == (c.Entry(root / "nowhere", "missing"),)


def test_browse_lists_folders_with_signals_and_no_hidden_or_skipped_ones(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    _tree(root)
    (root / ".cache" / "inner" / ".git").mkdir(parents=True)
    listed = c.browse(root)
    assert listed.state == "present"
    by_name = {e.name: e for e in listed.entries}
    assert set(by_name) == {"Logo", "app", "docs-only", "infra", "site.com"}
    assert by_name["app"].signals == ("git", "specify")
    assert by_name["Logo"].signals == ()


def test_scan_view_matches_the_contract(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    _tree(root)
    (root / "app" / "backend").mkdir()
    (root / "app" / "backend" / "CLAUDE.md").write_text("x\n")
    claude_dir = tmp_path / "claude"
    real = root.resolve()
    (claude_dir / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(real / "app"))).mkdir(parents=True)
    result = c.scan(root)

    def already_in(p: Path) -> list[dict[str, str]]:
        return [{"project": "shop", "agent": "web"}] if p == real / "infra" else []

    view = c.scan_view(result, already_in=already_in, claude_dir=claude_dir)
    assert view["status"] == "stopped_early" and view["bound"] == "depth"  # app/a/b/c/deep
    cands = {Path(str(x["path"])).name: x for x in cast("list[dict[str, Any]]", view["candidates"])}
    assert "backend" not in cands  # folded unless asked
    assert set(cands["app"]) == {"path", "name", "signals", "depth", "seen_before"}
    assert cands["app"]["seen_before"] is True and cands["infra"]["seen_before"] is False
    assert cands["infra"]["already_in"] == [{"project": "shop", "agent": "web"}]
    folded = c.scan_view(result, show_folded=True, claude_dir=claude_dir)
    backend = next(
        x for x in cast("list[dict[str, Any]]", folded["candidates"]) if x["name"] == "backend"
    )
    assert backend["inside"] == str(real / "app")


# --- 012 T016: overlaps across projects (FR-018a, FR-037, FR-038) -------------------------------


def _ws(
    name: str,
    members: dict[str, Path],
    *,
    lead: Path | None = None,
    confirmed: tuple[cfg.OverlapConfirmation, ...] = (),
    archived: bool = False,
) -> cfg.Workspace:
    return cfg.Workspace(
        name=name,
        root=next(iter(members.values()), lead or Path("/")),
        members=tuple(
            cfg.Member(id=cfg.new_member_id(), name=n, path=p) for n, p in members.items()
        ),
        lead=cfg.Lead(folder=lead, overlap_confirmed=confirmed),
        archived_at=datetime.now(UTC) if archived else None,
    )


def _folders(tmp_path: Path, *names: str) -> list[Path]:
    out: list[Path] = []
    for n in names:
        (tmp_path / n).mkdir(parents=True, exist_ok=True)
        out.append((tmp_path / n).resolve())
    return out


def test_overlaps_equal_ancestor_descendant_and_unrelated(tmp_path: Path) -> None:
    x, sub, app, app2 = _folders(tmp_path, "x", "x/sub", "w/app", "w/app2")
    p = _ws("p", {"api": app}, lead=x)
    q = _ws("q", {"web": sub, "site": app, "other": app2})
    found = ov.Folders([p, q])
    by = {(o.subject.name, o.other.name): o.kind for o in found.check("p")}
    assert by == {("api", "site"): "equal", ("lead", "web"): "descendant"}
    assert {(o.other.name, o.kind) for o in found.check("q", ["lead"])} == set()  # q has no lead
    web_id = q.members[0].id
    assert web_id
    assert [(o.other.project, o.other.name, o.kind) for o in found.check("q", [web_id])] == [
        ("p", "lead", "ancestor")
    ]
    # A shared prefix is not a parent, either way round.
    assert ov.relation(str(app), str(app2)) is None
    assert ov.relation(str(app2), str(app)) is None
    # Only overlaps with a lead need the owner's confirmation (FR-037, FR-038).
    needs = {o.other.name: o.needs_confirmation for o in found.check("p")}
    assert needs == {"site": False, "web": True}
    assert [o.view() for o in ov.unconfirmed(found.check("p"))] == [
        {
            "kind": "descendant",
            "project": "q",
            "agent": "web",
            "participant": web_id,
            "path": str(sub),
        }
    ]
    assert found.already_in(app) == [
        {"project": "p", "agent": "api"},
        {"project": "q", "agent": "site"},
    ]


def test_overlaps_compare_resolved_folders(tmp_path: Path) -> None:
    (real,) = _folders(tmp_path, "real")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    p = _ws("p", {"api": link})
    q = _ws("q", {"api": real / "." / ".." / "real"})
    assert [(o.kind, o.other.project) for o in ov.Folders([p, q]).check("p")] == [("equal", "q")]


def test_archived_projects_and_agents_are_left_out_unless_asked(
    locs: paths.Locations, tmp_path: Path
) -> None:
    x, y = _folders(tmp_path, "x", "y")
    cfg.save_workspace(locs, _ws("p", {"api": x}))
    cfg.save_workspace(locs, _ws("q", {"api": x}, archived=True))
    r = _ws("r", {"api": y, "old": x})
    r = r.model_copy(
        update={
            "members": (
                r.members[0],
                r.members[1].model_copy(update={"archived_at": datetime.now(UTC)}),
            )
        }
    )
    cfg.save_workspace(locs, r)
    assert ov.Folders.load(locs).check("p") == []
    archived = _ws("q", {"api": x}, archived=True)
    assert ov.Folders([_ws("p", {"api": x}), archived]).check("p") == []
    every = ov.Folders.load(locs, include_archived=True).check("p")
    assert {o.other.project for o in every} == {"q", "r"}
    # The project as a request would leave it stands for its own file.
    moved = _ws("p", {"api": y})
    assert [o.other.project for o in ov.Folders.load(locs, replacing=moved).check("p")] == ["r"]


def test_a_confirmation_counts_only_while_both_folders_are_unchanged(tmp_path: Path) -> None:
    x, sub, other = _folders(tmp_path, "x", "x/sub", "x/other")
    q = _ws("q", {"web": sub})
    p = _ws("p", {}, lead=x)
    (overlap,) = ov.Folders([p, q]).check("p")
    assert ov.unconfirmed([overlap]) == [overlap]
    entries = ov.confirmation_entries(overlap)
    p = p.model_copy(update={"lead": p.lead.model_copy(update={"overlap_confirmed": entries})})
    assert ov.unconfirmed(ov.Folders([p, q]).check("p")) == []
    # Recorded in the other project's lead list, the same confirmation counts too.
    assert ov.unconfirmed(ov.Folders([p, q]).check("q")) == []
    # One side alone is no confirmation.
    half = p.lead.model_copy(update={"overlap_confirmed": entries[:1]})
    assert len(ov.unconfirmed(ov.Folders([p.model_copy(update={"lead": half}), q]).check("p"))) == 1
    # The agent moved: the overlap changed, the old confirmation no longer counts.
    q_moved = q.model_copy(update={"members": (q.members[0].model_copy(update={"path": other}),)})
    assert len(ov.unconfirmed(ov.Folders([p, q_moved]).check("p"))) == 1
    # The lead moved (still around the agent): likewise.
    p_moved = p.model_copy(
        update={"lead": p.lead.model_copy(update={"folder": tmp_path.resolve()})}
    )
    assert len(ov.unconfirmed(ov.Folders([p_moved, q]).check("p"))) == 1
