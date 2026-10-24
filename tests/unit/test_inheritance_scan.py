from __future__ import annotations

from pathlib import Path

import pytest

from rubban.discovery import inheritance as inh


def _home(tmp_path: Path, with_user_md: bool = False) -> Path:
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True, exist_ok=True)
    if with_user_md:
        (home / ".claude" / "CLAUDE.md").write_text("user prefs\n")
    return home


def test_parent_claude_md_and_local_are_listed_and_excludable(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    member = root / "app"
    member.mkdir(parents=True)
    (member / "CLAUDE.md").write_text("own\n")
    (root / "CLAUDE.md").write_text("root rules\n")
    (root / "CLAUDE.local.md").write_text("root local\n")
    srcs = inh.scan(member, home=_home(tmp_path))
    by_kind = {(s.kind, s.path.name) for s in srcs}
    assert (inh.Kind.CLAUDE_MD, "CLAUDE.md") in by_kind
    assert (inh.Kind.CLAUDE_LOCAL_MD, "CLAUDE.local.md") in by_kind
    assert all(
        s.excludable for s in srcs if s.kind in (inh.Kind.CLAUDE_MD, inh.Kind.CLAUDE_LOCAL_MD)
    )
    assert all(s.path.parent != member.resolve() for s in srcs)  # own files are not inherited


def test_parent_claude_md_hides_member_agents_md(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    member = root / "infra"
    member.mkdir(parents=True)
    (member / "AGENTS.md").write_text("member agents\n")
    (root / "CLAUDE.md").write_text("root rules\n")
    src = next(s for s in inh.scan(member, home=_home(tmp_path)) if s.kind is inh.Kind.CLAUDE_MD)
    assert inh.Effect.HIDES_MEMBER_AGENTS_MD in src.effects


def test_parent_agents_md_is_offered_as_fallback(tmp_path: Path) -> None:
    """Excluding a CLAUDE.md can switch an AGENTS.md fallback on, so it is always offered and
    excluded unless kept (Phase 3 review finding)."""
    root = tmp_path / "ws"
    member = root / "m"
    member.mkdir(parents=True)
    (root / "AGENTS.md").write_text("parent agents\n")
    (root / "CLAUDE.md").write_text("parent claude\n")
    srcs = inh.scan(member, home=_home(tmp_path))
    agents = next(s for s in srcs if s.kind is inh.Kind.AGENTS_MD)
    assert agents.excludable and inh.Effect.FALLBACK_ONLY in agents.effects
    keep_claude_only = {(root / "CLAUDE.md").resolve()}
    assert agents.path in inh.excludes_for(srcs, keep_claude_only)


def test_dot_claude_claude_md_and_rules_are_listed(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    member = root / "m"
    member.mkdir(parents=True)
    (root / ".claude" / "rules" / "sub").mkdir(parents=True)
    (root / ".claude" / "CLAUDE.md").write_text("x\n")
    (root / ".claude" / "rules" / "a.md").write_text("x\n")
    (root / ".claude" / "rules" / "sub" / "b.md").write_text("x\n")
    home = _home(tmp_path)
    (home / ".claude" / "rules").mkdir()
    (home / ".claude" / "rules" / "mine.md").write_text("x\n")
    srcs = inh.scan(member, home=home)
    names = {(s.kind, s.path.name, s.origin.split(":")[0]) for s in srcs}
    assert (inh.Kind.CLAUDE_MD, "CLAUDE.md", "parent") in names
    assert (inh.Kind.RULES, "a.md", "parent") in names
    assert (inh.Kind.RULES, "b.md", "parent") in names
    assert (inh.Kind.RULES, "mine.md", "user") in names
    assert all(s.excludable for s in srcs if s.origin != "user")
    assert not next(s for s in srcs if s.path.name == "mine.md").excludable


def test_escaped_space_import_and_depth_limit(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    member = root / "m"
    member.mkdir(parents=True)
    (root / "Design Docs").mkdir()
    (root / "Design Docs" / "rules.md").write_text("@h1.md\n")
    for i in range(1, 6):
        (root / "Design Docs" / f"h{i}.md").write_text(f"@h{i + 1}.md\n")
    (root / "CLAUDE.md").write_text("@Design\\ Docs/rules.md\n")
    imports = [
        s.path.name for s in inh.scan(member, home=_home(tmp_path)) if s.kind is inh.Kind.IMPORT
    ]
    assert imports[0] == "rules.md"
    assert len(imports) == 4  # four hops at most


def test_imports_follow_parent_and_are_not_excludable(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    member = root / "m"
    member.mkdir(parents=True)
    (root / "CLAUDE.md").write_text("rules\n@extra.md\n```\n@not-an-import.md\n```\n")
    (root / "extra.md").write_text("extra\n@CLAUDE.md\n")  # cycle back
    (root / "not-an-import.md").write_text("x\n")
    srcs = inh.scan(member, home=_home(tmp_path))
    imports = [s for s in srcs if s.kind is inh.Kind.IMPORT]
    assert [s.path.name for s in imports] == ["extra.md"]
    assert not imports[0].excludable
    assert imports[0].via == (root / "CLAUDE.md").resolve()


def test_user_level_claude_md(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    member = root / "m"
    member.mkdir(parents=True)
    srcs = inh.scan(member, home=_home(tmp_path, with_user_md=True))
    user = [s for s in srcs if s.origin == "user"]
    assert user and user[0].excludable


def test_user_level_follows_claude_config_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The user level is CLAUDE_CONFIG_DIR when set (else ~/.claude): its CLAUDE.md and rules,
    never the home folder's; the home folder's .claude rules are then a parent's like any."""
    member = tmp_path / "home" / "ws" / "m"
    member.mkdir(parents=True)
    home = _home(tmp_path, with_user_md=True)
    (home / ".claude" / "rules").mkdir()
    (home / ".claude" / "rules" / "home.md").write_text("x\n")
    config = tmp_path / "scratch-config"
    (config / "rules").mkdir(parents=True)
    (config / "CLAUDE.md").write_text("scratch\n")
    (config / "rules" / "mine.md").write_text("x\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    srcs = inh.scan(member)
    user = {s.path for s in srcs if s.origin == "user"}
    assert user == {(config / "CLAUDE.md").resolve(), (config / "rules" / "mine.md").resolve()}
    home_rule = next(s for s in srcs if s.path.name == "home.md")
    assert home_rule.origin == f"parent:{home.resolve()}" and home_rule.excludable
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")  # unset: ~/.claude, as before
    srcs = inh.scan(member)
    assert {s.path for s in srcs if s.origin == "user"} == {
        (home / ".claude" / "rules" / "home.md").resolve()
    }  # its CLAUDE.md is listed first as the home folder's own .claude/CLAUDE.md, as before
    assert (home / ".claude" / "CLAUDE.md").resolve() in {s.path for s in srcs}
    assert not any(s.path.is_relative_to(config) for s in srcs)


def test_excludes_are_unticked_excludable_sources(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    member = root / "m"
    member.mkdir(parents=True)
    (root / "CLAUDE.md").write_text("a\n")
    (root / "CLAUDE.local.md").write_text("b\n")
    srcs = inh.scan(member, home=_home(tmp_path))
    keep = {(root / "CLAUDE.md").resolve()}
    assert inh.excludes_for(srcs, keep) == [(root / "CLAUDE.local.md").resolve()]


def test_imported_rule_keeps_its_own_excludable_entry(tmp_path: Path) -> None:
    root = tmp_path / "ws"
    member = root / "m"
    member.mkdir(parents=True)
    (root / ".claude" / "rules").mkdir(parents=True)
    (root / ".claude" / "rules" / "a.md").write_text("rule\n")
    (root / "CLAUDE.md").write_text("@.claude/rules/a.md\n")
    srcs = inh.scan(member, home=_home(tmp_path))
    rule = [s for s in srcs if s.path.name == "a.md"]
    assert len(rule) == 1 and rule[0].kind is inh.Kind.RULES and rule[0].excludable
    assert rule[0].path in inh.excludes_for(srcs, set())


def test_an_imported_credentials_file_is_listed_but_never_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Constitution I (akhiq T090 cycle 4 B3): an @import naming Claude's credentials is shown
    by path; the scan never opens it."""
    root = tmp_path / "ws"
    member = root / "m"
    member.mkdir(parents=True)
    home = _home(tmp_path)
    creds = home / ".claude" / ".credentials.json"
    creds.write_text("@nested.md\n")
    (root / "CLAUDE.md").write_text(f"rules\n@{creds}\n")
    read: list[Path] = []
    real = Path.read_text

    def spy(self: Path, *a: object, **k: object) -> str:
        read.append(self.resolve())
        return real(self, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", spy)
    srcs = inh.scan(member, home=home)
    assert creds.resolve() in [s.path for s in srcs if s.kind is inh.Kind.IMPORT]
    assert creds.resolve() not in read


def test_012_a_folder_change_stays_shown_until_refreshed(  # type: ignore[no-untyped-def]
    tmp_path: Path, locs, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-013, FR-018: each Agents page load observes the folder and stores it, never touching
    the baseline, so a new signal and a newly found instruction file stay shown (the file
    undecided, so excluded) across loads until the owner refreshes."""
    from rubban.config import models as cfg
    from rubban.discovery import candidates as disc
    from rubban.service import manage
    from rubban.store import db

    monkeypatch.setenv("HOME", str(_home(tmp_path)))
    root = tmp_path / "ws"
    (root / "api" / ".git").mkdir(parents=True)
    api = root / "api"
    ws = cfg.Workspace.model_validate({"name": "demo", "root": str(root), "members": [
        {"name": "api", "path": str(api), "detected": list(disc.signals_for(api))}]})  # fmt: skip
    cfg.save_workspace(locs, cfg.with_ids(ws))
    conn = db.connect(locs.database)
    first = manage.observe_agent(conn, ws, "api")
    assert first is not None and not first["signals_changed"] and first["undecided"] == []
    (api / "AGENTS.md").write_text("agent notes\n")
    (root / "CLAUDE.md").write_text("new rules\n")
    for _ in range(2):  # repeated loads: still shown
        now = manage.observe_agent(conn, ws, "api")
        assert now is not None and now["signals_changed"]
        assert now["undecided"] == [str((root / "CLAUDE.md").resolve())]
    saved = cfg.load_workspace(locs.workspaces / "demo.toml")
    assert saved.members[0].detected == ws.members[0].detected  # the baseline untouched
    manage.refresh_member(locs, "demo", "api", source="cli")
    fresh = cfg.load_workspace(locs.workspaces / "demo.toml")
    after = manage.observe_agent(conn, fresh, "api")
    assert after is not None and not after["signals_changed"] and after["undecided"] == []
