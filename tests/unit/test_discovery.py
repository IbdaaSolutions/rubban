from __future__ import annotations

from pathlib import Path

from rubban.discovery import candidates as c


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
    assert c.slugify("Tawaasal_App") == "tawaasal-app"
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
