from __future__ import annotations

from pathlib import Path

import pytest

from rubban import paths
from rubban.config import models as cfg

REPO = Path(__file__).resolve().parents[2]


def _ws_toml(extra_member: str = "", **over: str) -> str:
    base = {
        "name": '"demo"',
        "root": '"/tmp/demo-root"',
    }
    base.update(over)
    head = "\n".join(f"{k} = {v}" for k, v in base.items())
    return f"""schema = 1
{head}

[[members]]
name = "api"
path = "/tmp/demo-root/api"
role = "Backend"
{extra_member}
"""


def _load(tmp_path: Path, text: str) -> cfg.Workspace:
    p = tmp_path / "w.toml"
    p.write_text(text, encoding="utf-8")
    return cfg.load_workspace(p)


def test_shipped_examples_parse_with_real_loader() -> None:
    ws = cfg.load_workspace(REPO / "examples" / "workspace.example.toml")
    assert [m.name for m in ws.members] == ["api", "web"]
    svc = cfg.load_service(REPO / "examples" / "rubban.example.toml")
    assert svc.terminal.enabled is False
    assert svc.listen.host == "127.0.0.1"
    assert svc.trusted_proxies == ()


def test_defaults_service_when_missing(tmp_path: Path) -> None:
    svc = cfg.load_service(tmp_path / "nope.toml")
    assert svc.terminal.enabled is False


@pytest.mark.parametrize(
    ("text_extra", "code"),
    [
        ('name = "lead"', None),
        ("bypass_permissions = true", "bypass_permissions_not_supported"),
        ("unknown_key = 1", "extra_forbidden"),
    ],
)
def test_member_rules(tmp_path: Path, text_extra: str, code: str | None) -> None:
    if text_extra.startswith("name"):
        text = _ws_toml().replace('name = "api"', 'name = "lead"')
        code = "member_name_reserved"
    else:
        text = _ws_toml(text_extra)
    with pytest.raises(cfg.ConfigError) as exc:
        _load(tmp_path, text)
    assert exc.value.code == code


def test_side_windows_cannot_take_a_copy_windows_name(tmp_path: Path) -> None:
    """Codex G010-3: wt-<slug> is the window of a conversation in a separate copy."""
    extra = '[[members.start_commands]]\nname = "wt-dev"\ncommand = "npm run dev"'
    with pytest.raises(cfg.ConfigError) as exc:
        _load(tmp_path, _ws_toml(extra))
    assert exc.value.code == "start_command_name_reserved"
    ok = '[[members.start_commands]]\nname = "dev-wt"\ncommand = "npm run dev"'
    assert _load(tmp_path, _ws_toml(ok)).members[0].start_commands[0].name == "dev-wt"


def test_relative_paths_rejected(tmp_path: Path) -> None:
    with pytest.raises(cfg.ConfigError) as exc:
        _load(tmp_path, _ws_toml(root='"relative/root"'))
    assert exc.value.code == "path_not_absolute"


def test_bad_slug(tmp_path: Path) -> None:
    with pytest.raises(cfg.ConfigError):
        _load(tmp_path, _ws_toml(name='"Bad_Name"'))


def test_duplicate_member_names(tmp_path: Path) -> None:
    dup = '\n[[members]]\nname = "api"\npath = "/tmp/x"\n'
    with pytest.raises(cfg.ConfigError) as exc:
        _load(tmp_path, _ws_toml() + dup)
    assert exc.value.code == "member_names_not_unique"


def _ip(*parts: int) -> str:
    return ".".join(
        str(p) for p in parts
    )  # synthetic addresses, built so no literal IP is committed


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "::1", "localhost", _ip(10, 0, 0, 5), _ip(192, 168, 1, 2), _ip(100, 100, 1, 1)],
)
def test_listen_private_hosts_ok(tmp_path: Path, host: str) -> None:
    p = tmp_path / "r.toml"
    p.write_text(f'[listen]\nhost = "{host}"\n', encoding="utf-8")
    assert cfg.load_service(p).listen.host == host


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "8.8.8.8", "example.com"])  # private-data: allow
def test_listen_public_or_any_refused(tmp_path: Path, host: str) -> None:
    p = tmp_path / "r.toml"
    p.write_text(f'[listen]\nhost = "{host}"\n', encoding="utf-8")
    with pytest.raises(cfg.ConfigError):
        cfg.load_service(p)


def test_trusted_proxies_must_be_top_level(tmp_path: Path) -> None:
    p = tmp_path / "r.toml"
    p.write_text('[listen]\nhost = "127.0.0.1"\ntrusted_proxies = ["127.0.0.1"]\n', "utf-8")
    with pytest.raises(cfg.ConfigError) as exc:
        cfg.load_service(p)
    assert exc.value.code == "extra_forbidden"


def test_save_roundtrip_private_file(tmp_path: Path) -> None:
    locs = paths.Locations(config=tmp_path / "c", state=tmp_path / "s", runtime=tmp_path / "r")
    ws = cfg.Workspace.model_validate(
        {
            "name": "demo",
            "root": str(tmp_path / "root"),
            "members": [{"name": "api", "path": str(tmp_path / "root" / "api")}],
        }
    )
    target = cfg.save_workspace(locs, ws)
    assert oct(target.stat().st_mode & 0o777) == "0o600"
    assert cfg.load_workspace(target) == ws
    assert cfg.list_workspaces(locs) == ["demo"]


def test_save_refuses_config_inside_member(tmp_path: Path) -> None:
    member = tmp_path / "root" / "api"
    member.mkdir(parents=True)
    locs = paths.Locations(config=member / ".rub", state=tmp_path / "s", runtime=tmp_path / "r")
    ws = cfg.Workspace.model_validate(
        {
            "name": "demo",
            "root": str(tmp_path / "root"),
            "members": [{"name": "api", "path": str(member)}],
        }
    )
    with pytest.raises(paths.UnsafeLocationError):
        cfg.save_workspace(locs, ws)
    assert not (member / ".rub").exists()


@pytest.mark.parametrize("bad", ["-x", "--dangerously-skip-permissions", "-"])
def test_names_cannot_start_with_dash(bad: str) -> None:
    with pytest.raises(ValueError):
        cfg.Member(name=bad, path=Path("/tmp/x"))


def test_trusting_every_peer_is_refused(tmp_path: Path) -> None:
    p = tmp_path / "r.toml"
    p.write_text('trusted_proxies = ["0.0.0.0/0"]\n', encoding="utf-8")
    with pytest.raises(cfg.ConfigError) as exc:
        cfg.load_service(p)
    assert exc.value.code == "trusted_proxy_too_broad"


def test_room_mention_names_are_reserved() -> None:
    for name in ("lead", "all"):  # "all" is the room's everyone-mention
        with pytest.raises(ValueError):
            cfg.Member(name=name, path=Path("/x"))


@pytest.mark.parametrize(
    "hosts",
    ['"private"', f'["127.0.0.1", "{_ip(10, 0, 0, 5)}"]', f'["::1", "{_ip(100, 100, 1, 1)}"]'],
)
def test_listen_several_private_hosts_ok(tmp_path: Path, hosts: str) -> None:
    p = tmp_path / "r.toml"
    p.write_text(f"[listen]\nhost = {hosts}\n", encoding="utf-8")
    cfg.load_service(p)


@pytest.mark.parametrize(
    "hosts",
    [
        "[]",
        '["127.0.0.1", "0.0.0.0"]',  # private-data: allow
        '["127.0.0.1", "8.8.8.8"]',  # private-data: allow
        '["127.0.0.1", "127.0.0.1"]',
        '["127.0.0.1", "private"]',
        '["127.0.0.1", "localhost"]',
        '["private"]',
        '["localhost"]',
    ],
)
def test_listen_list_with_any_public_refused(tmp_path: Path, hosts: str) -> None:
    p = tmp_path / "r.toml"
    p.write_text(f"[listen]\nhost = {hosts}\n", encoding="utf-8")
    with pytest.raises(cfg.ConfigError):
        cfg.load_service(p)


@pytest.mark.parametrize(
    "command",
    ["claude --dangerously-skip-permissions", "claude --permission-mode bypassPermissions",
     "claude --allow-dangerously-skip-permissions",
     "claude --permission-mode bypass''Permissions", 'claude --dangerously-""skip-permissions',
     "claude --dangerously\\-skip-permissions"],
)  # fmt: skip
def test_a_side_window_can_never_bypass_permissions(command: str) -> None:
    """Constitution IV: start commands run unseen by the board (akhiq T090 cycle 4 W2)."""
    with pytest.raises(ValueError, match="start_command_bypass"):
        cfg.StartCommand(name="dev", command=command)
    cfg.StartCommand(name="dev", command="npm run dev")


def test_member_paths_are_normalised() -> None:
    """akhiq T090 cycle 4: "/ws/x/../api" and "/ws/api" are one folder, so one member."""
    assert cfg.Member(name="api", path=Path("/ws/x/../api")).path == Path("/ws/api")


# --- 002: history, board, presets, member brief/worktrees (contracts/workspace-config.md) ---


def test_002_defaults(tmp_path: Path) -> None:
    ws = _load(tmp_path, _ws_toml())
    assert (ws.history.max_age_days, ws.history.max_messages) == (365, 2000)
    assert ws.board.start_conversations is True
    assert ws.presets == ()
    assert (ws.members[0].brief, ws.members[0].worktrees) == (False, False)


@pytest.mark.parametrize(
    ("section", "code"),
    [
        ("[history]\nmax_age_days = 0", "greater_than_equal"),
        ("[history]\nmax_age_days = 3651", "less_than_equal"),
        ("[history]\nmax_messages = 49", "greater_than_equal"),
        ("[history]\nmax_messages = 20001", "less_than_equal"),
        ('[[presets]]\nname = "p"\nmode = "bypassPermissions"', "literal_error"),
        ('[[presets]]\nname = "p"\npermission_mode = "auto"', "extra_forbidden"),
        ('[[presets]]\nname = "p"\n[[presets]]\nname = "p"', "preset_names_not_unique"),
    ],
)
def test_002_ranges_and_preset_rules(tmp_path: Path, section: str, code: str) -> None:
    text = _ws_toml().replace("[[members]]", f"{section}\n\n[[members]]", 1)
    with pytest.raises(cfg.ConfigError) as err:
        _load(tmp_path, text)
    assert err.value.code == code


def test_002_dump_stays_tidy_and_round_trips(tmp_path: Path) -> None:
    ws = _load(tmp_path, _ws_toml())
    text = cfg.dump_workspace(ws)
    for absent in ("[history]", "[board]", "presets", "brief", "worktrees"):
        assert absent not in text
    custom = _load(
        tmp_path,
        _ws_toml("brief = true").replace(
            "[[members]]",
            '[history]\nmax_age_days = 30\n\n[[presets]]\nname = "r"\n\n[[members]]',
            1,
        ),
    )
    again = tmp_path / "again.toml"
    again.write_text(cfg.dump_workspace(custom), encoding="utf-8")
    back = cfg.load_workspace(again)
    assert back.history.max_age_days == 30
    assert back.presets[0].name == "r"
    assert back.members[0].brief is True


def test_console_is_off_by_default_and_keep_days_is_bounded(tmp_path: Path) -> None:
    """009 FR-004, FR-006: off unless turned on; the record keeps 1 to 3650 days, 90 by default."""
    svc = cfg.load_service(tmp_path / "nope.toml")
    assert (svc.console.enabled, svc.console.keep_days) == (False, 90)
    p = tmp_path / "rubban.toml"
    p.write_text("schema = 1\n[console]\nenabled = true\nkeep_days = 7\n", encoding="utf-8")
    on = cfg.load_service(p)
    assert (on.console.enabled, on.console.keep_days) == (True, 7)
    for bad in ("keep_days = 0", "keep_days = 3651", "shell = true"):
        p.write_text(f"schema = 1\n[console]\n{bad}\n", encoding="utf-8")
        with pytest.raises(cfg.ConfigError):
            cfg.load_service(p)


# --- 011: [tickets] (data-model.md) ---


def test_011_tickets_defaults_and_derived_prefix(tmp_path: Path) -> None:
    ws = _load(tmp_path, _ws_toml())
    assert ws.tickets.lead_may_add_agents is False
    assert ws.tickets.folder_limit == 3
    assert ws.ticket_prefix == cfg.derive_prefix(ws.name)
    assert "[tickets]" not in cfg.dump_workspace(ws)


@pytest.mark.parametrize(
    ("slug", "prefix"),
    [("rubban", "RU"), ("my-web-app", "MWA"), ("a-b-c-d", "ABCD"), ("a-b-c-d-e", "AB"),
     ("x2-api", "XA"), ("42", "T"), ("q", "Q")],
)  # fmt: skip
def test_011_prefix_derivation(slug: str, prefix: str) -> None:
    assert cfg.derive_prefix(slug) == prefix


@pytest.mark.parametrize(
    ("section", "code"),
    [
        ("[tickets]\nfolder_limit = 0", "greater_than_equal"),
        ("[tickets]\nfolder_limit = 9", "less_than_equal"),
        ('[tickets]\nprefix = "R2"', "ticket_prefix_invalid"),
        ('[tickets]\nprefix = "ABCDEFG"', "ticket_prefix_invalid"),
        ('[tickets]\nprefix = "ÄB"', "ticket_prefix_invalid"),
        ("[tickets]\nauto = true", "extra_forbidden"),
    ],
)
def test_011_tickets_ranges(tmp_path: Path, section: str, code: str) -> None:
    text = _ws_toml().replace("[[members]]", f"{section}\n\n[[members]]", 1)
    with pytest.raises(cfg.ConfigError) as err:
        _load(tmp_path, text)
    assert err.value.code == code


def test_011_prefix_is_upper_cased_and_round_trips(tmp_path: Path) -> None:
    text = _ws_toml().replace(
        "[[members]]", '[tickets]\nprefix = "ab"\nlead_may_add_agents = true\n\n[[members]]', 1
    )
    ws = _load(tmp_path, text)
    assert ws.ticket_prefix == "AB"
    again = tmp_path / "again.toml"
    again.write_text(cfg.dump_workspace(ws), encoding="utf-8")
    back = cfg.load_workspace(again)
    assert (back.ticket_prefix, back.tickets.lead_may_add_agents) == ("AB", True)


def test_011_prefix_clashes_name_every_project(tmp_path: Path) -> None:
    text = _ws_toml().replace("[[members]]", '[tickets]\nprefix = "QA"\n\n[[members]]', 1)
    one = _load(tmp_path, text)
    two = one.model_copy(update={"name": "other"})
    three = one.model_copy(update={"name": "third", "tickets": cfg.TicketsCfg(prefix="ZZ")})
    assert cfg.prefix_clashes([one, two, three]) == {"QA": [one.name, "other"]}


@pytest.mark.parametrize("name", ["api", "term", "i18n", "console", "assets"])
def test_011_a_project_never_shadows_the_services_own_paths(tmp_path: Path, name: str) -> None:
    """FR-005a: board addresses are /<project>/…, so these names are the service's."""
    with pytest.raises(cfg.ConfigError) as err:
        _load(tmp_path, _ws_toml(name=f'"{name}"'))
    assert err.value.code == "project_name_reserved"
