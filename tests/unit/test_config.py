from __future__ import annotations

import json
import tomllib
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import cast

import pytest
import typer
from typer.testing import CliRunner

from rubban import paths, updates
from rubban.cli import app, common
from rubban.config import models as cfg
from rubban.messages import msg
from rubban.service import manage
from rubban.store import db, repo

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
            "members": [
                {"name": "api", "id": "a1b2c3d4e5f6", "path": str(tmp_path / "root" / "api")}
            ],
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
    assert ws.tickets.lead_may_add_agents is None  # as the server says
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


# --- 012: member ids, archive, lead folder, projects with no member ------------------------------


def _locs(tmp_path: Path) -> paths.Locations:
    return paths.Locations(config=tmp_path / "c", state=tmp_path / "s", runtime=tmp_path / "r")


def _ws(tmp_path: Path, **over: object) -> cfg.Workspace:
    data: dict[str, object] = {
        "name": "demo",
        "root": str(tmp_path / "root"),
        "members": [{"name": "api", "path": str(tmp_path / "root" / "api")}],
    }
    data.update(over)
    return cfg.Workspace.model_validate(data)


@pytest.mark.parametrize("name", ["workspace.example.toml"])
def test_012_pre_012_files_load_unchanged(tmp_path: Path, name: str) -> None:
    """A file written before 012 (no ids, no archive, no lead folder) loads, and dumping it
    adds nothing but what it already said."""
    ws = cfg.load_workspace(REPO / "examples" / name)
    assert all(m.id is None and m.archived_at is None for m in ws.members)
    assert ws.archived_at is None
    assert (ws.lead.folder, ws.lead.inherit, ws.lead.overlap_confirmed) == (None, (), ())
    text = cfg.dump_workspace(ws)
    for absent in ("id =", "archived_at", "folder", "overlap_confirmed"):
        assert absent not in text
    plain = _load(tmp_path, _ws_toml())
    assert cfg.dump_workspace(_load(tmp_path, cfg.dump_workspace(plain))) == cfg.dump_workspace(
        plain
    )


def test_012_save_gives_ids_once_and_edits_keep_them(tmp_path: Path) -> None:
    locs = _locs(tmp_path)
    target = cfg.save_workspace(locs, _ws(tmp_path))
    first = cfg.load_workspace(target)
    mid = first.members[0].id
    assert mid is not None and len(mid) == 12 and cfg.MEMBER_ID_RE.match(mid)
    assert cfg.dump_workspace(first).count("id = ") == 1
    # An edit (role, then a rename) keeps the id; a new member gets its own.
    edited = first.model_copy(update={"members": (
        first.members[0].model_copy(update={"role": "Backend", "name": "core"}),
        cfg.Member(name="web", path=tmp_path / "root" / "web"),
    )})  # fmt: skip
    cfg.save_workspace(locs, edited)
    again = cfg.load_workspace(target)
    assert again.members[0].id == mid and again.members[0].name == "core"
    assert again.members[1].id not in (None, mid)
    cfg.save_workspace(locs, again)
    assert cfg.load_workspace(target) == again  # saving again changes nothing


@pytest.mark.parametrize("bad", ["short", "UPPERCASE123", "has-dash-123", "a" * 13])
def test_012_member_id_shape(tmp_path: Path, bad: str) -> None:
    with pytest.raises(cfg.ConfigError) as err:
        _load(tmp_path, _ws_toml(f'id = "{bad}"'))
    assert err.value.code == "string_pattern_mismatch"


def test_012_member_ids_unique(tmp_path: Path) -> None:
    root = tmp_path / "root"
    with pytest.raises(ValueError, match="member_ids_not_unique"):
        _ws(tmp_path, members=[
            {"name": "api", "id": "abcdefabcdef", "path": str(root / "api")},
            {"name": "web", "id": "abcdefabcdef", "path": str(root / "web")},
        ])  # fmt: skip


def test_012_no_agents(tmp_path: Path) -> None:
    """FR-012: no member is fine with the lead on; no member and no lead is refused."""
    lead_only = _ws(tmp_path, members=[])
    assert lead_only.members == ()
    text = cfg.dump_workspace(lead_only)
    assert "members" not in text
    assert _load(tmp_path, text) == lead_only
    with pytest.raises(ValueError, match="no_agents"):
        _ws(tmp_path, members=[], lead={"enabled": False})
    with pytest.raises(cfg.ConfigError) as err:
        _load(tmp_path, 'schema = 1\nname = "demo"\nroot = "/tmp/x"\n\n[lead]\nenabled = false\n')
    assert err.value.code == "no_agents"
    assert _ws(tmp_path, lead={"enabled": False}).members[0].name == "api"


def test_012_lead_folder_must_be_absolute(tmp_path: Path) -> None:
    with pytest.raises(cfg.ConfigError) as err:
        _load(
            tmp_path, _ws_toml().replace("[[members]]", '[lead]\nfolder = "rel/x"\n\n[[members]]')
        )
    assert err.value.code == "path_not_absolute"
    with pytest.raises(ValueError, match="path_not_absolute"):
        _ws(tmp_path, lead={"inherit": ["CLAUDE.md"]})


@pytest.mark.parametrize("where", ["config", "state", "runtime", "lead_dir"])
def test_012_lead_folder_cannot_be_one_of_rubbans_folders(tmp_path: Path, where: str) -> None:
    locs = _locs(tmp_path)
    folder = locs.lead_dir("demo") if where == "lead_dir" else getattr(locs, where) / "x"
    ws = _ws(tmp_path, lead={"folder": str(folder)})
    with pytest.raises(cfg.ConfigError) as err:
        cfg.save_workspace(locs, ws)
    assert err.value.code == "lead_folder_rubban"
    assert not locs.workspaces.exists()
    # Known at load time when the caller says where Rubban's folders are.
    target = tmp_path / "w.toml"
    target.write_text(cfg.dump_workspace(ws), encoding="utf-8")
    with pytest.raises(cfg.ConfigError) as err:
        cfg.load_workspace(target, locs)
    assert err.value.code == "lead_folder_rubban"


def test_012_rubbans_folders_cannot_live_in_the_lead_folder(tmp_path: Path) -> None:
    lead = tmp_path / "leadhome"
    locs = paths.Locations(config=lead / ".rub", state=tmp_path / "s", runtime=tmp_path / "r")
    ws = _ws(tmp_path, lead={"folder": str(lead)})
    assert lead in ws.protected_roots()
    with pytest.raises(paths.UnsafeLocationError):
        cfg.save_workspace(locs, ws)


def test_012_lead_folder_round_trips_and_a_vanished_one_still_loads(tmp_path: Path) -> None:
    """FR-039: existence is checked when chosen and at launch, never on load."""
    locs = _locs(tmp_path)
    lead = tmp_path / "leadhome"
    lead.mkdir()
    ws = _ws(tmp_path, lead={
        "folder": str(lead / "sub" / ".."),
        "inherit": [str(tmp_path / "CLAUDE.md")],
        "detected": ["git"],
        "overlap_confirmed": [{"project": "demo", "participant": "lead", "path": str(lead)}],
    })  # fmt: skip
    assert ws.lead.folder == lead
    target = cfg.save_workspace(locs, ws)
    lead.rmdir()
    back = cfg.load_workspace(target, locs)
    assert back.lead == ws.lead


def test_012_overlap_participant_is_a_member_id_or_the_lead(tmp_path: Path) -> None:
    entry = {"project": "demo", "participant": "api", "path": str(tmp_path)}
    with pytest.raises(ValueError, match="participant"):
        _ws(tmp_path, lead={"overlap_confirmed": [entry]})
    entry["participant"] = "abcdefabcdef"
    assert _ws(tmp_path, lead={"overlap_confirmed": [entry]}).lead.overlap_confirmed[0].path


def test_012_archived_projects_are_not_listed(tmp_path: Path) -> None:
    locs = _locs(tmp_path)
    when = "2026-10-01T09:00:00Z"
    cfg.save_workspace(locs, _ws(tmp_path))
    cfg.save_workspace(locs, _ws(tmp_path, name="old", archived_at=when))
    cfg.save_workspace(locs, _ws(tmp_path, name="half", members=[
        {"name": "api", "path": str(tmp_path / "root" / "api"), "archived_at": when},
    ]))  # fmt: skip
    (locs.workspaces / "broken.toml").write_text("not = [toml", encoding="utf-8")
    assert cfg.list_workspaces(locs) == ["broken", "demo", "half"]
    assert cfg.list_workspaces(locs, include_archived=True) == ["broken", "demo", "half", "old"]
    old = cfg.load_workspace(locs.workspaces / "old.toml")
    assert old.archived_at is not None and old.archived_at.year == 2026
    raw = tomllib.loads((locs.workspaces / "old.toml").read_text(encoding="utf-8"))
    assert isinstance(raw["archived_at"], datetime)  # a TOML time, not a quoted string
    half = cfg.load_workspace(locs.workspaces / "half.toml")
    assert half.members[0].archived_at is not None


def test_012_archive_times_carry_their_zone(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="timezone"):
        _ws(tmp_path, archived_at="2026-10-01T09:00:00")


# --- 012 T006: the one writer refuses what `rub member` refuses (FR-012) -------------------------


@pytest.fixture
def project(locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A saved project with one member (``api``) and a free folder (``tools``); tmux asked
    through a server that does not exist, so no session is ever seen (and none of the user's)."""
    monkeypatch.setenv("RUBBAN_TMUX_SOCKET", f"rubban-none-{uuid.uuid4().hex[:8]}")
    root = tmp_path / "root"
    (root / "api").mkdir(parents=True)
    (tmp_path / "tools").mkdir()
    cfg.save_workspace(locs, cfg.Workspace.model_validate({
        "name": "demo", "root": str(root), "lead": {"enabled": False},
        "members": [{"name": "api", "path": str(root / "api")}],
    }))  # fmt: skip
    return tmp_path / "tools"


def _manage_refusal(call: Callable[[], object]) -> manage.ManageError:
    with pytest.raises(manage.ManageError) as exc:
        call()
    return exc.value


_TAIL = "\n\nn\n\n\n"  # role, model, no start command, inherited files, slack
_PARITY = [
    # (case, typed into `rub member add`, the member the board sends, manage's code, CLI warning)
    ("reserved name", "lead\ntools" + _TAIL, {"name": "lead"}, "member_name_reserved",
     "cli:init.member.bad_name"),
    ("bad name", "-x\ntools" + _TAIL, {"name": "-x"}, "string_pattern_mismatch",
     "cli:init.member.bad_name"),
    ("taken name", "api\ntools" + _TAIL, {"name": "api"}, "name_taken",
     "cli:init.member.bad_name"),
    ("role too long", "tools\n" + "r" * 501 + "\nok\n\nn\n\n\n", {"role": "r" * 501},
     "string_too_long", "cli:init.member.role_too_long"),
    ("bypass window", "tools\n\n\ny\nsrv\nclaude --dangerously-skip-permissions\nn\n\n\n",
     {"start_commands": [{"name": "srv", "command": "claude --dangerously-skip-permissions"}]},
     "start_command_bypass", "cli:init.member.command_bypass"),
    ("window named claude", "tools\n\n\ny\nclaude\nn\n\n\n",
     {"start_commands": [{"name": "claude", "command": "sleep 1"}]},
     "start_command_names_not_unique", "cli:init.member.bad_command_name"),
    ("copy window name", "tools\n\n\ny\nwt-x\nsleep 1\nn\n\n\n",
     {"start_commands": [{"name": "wt-x", "command": "sleep 1"}]},
     "start_command_name_reserved", "cli:init.member.bad_command_name"),
]  # fmt: skip


@pytest.mark.parametrize(("typed", "sent", "code", "warning"),
                         [c[1:] for c in _PARITY], ids=[c[0] for c in _PARITY])  # fmt: skip
def test_012_manage_refuses_what_rub_member_refuses(
    locs: paths.Locations,
    project: Path,
    typed: str,
    sent: dict[str, object],
    code: str,
    warning: str,
) -> None:
    saved = locs.workspaces / "demo.toml"
    before = saved.read_bytes()
    member = {"name": "tools", "path": str(project)} | sent
    err = _manage_refusal(lambda: manage.add_member(locs, "demo", member, source="board"))
    assert (err.code, err.status) == (code, 409 if code == "name_taken" else 400)
    assert saved.read_bytes() == before  # a refused change writes nothing
    # The CLI refuses the same value (and asks again); only the value typed next is saved.
    r = CliRunner().invoke(app, ["member", "add", str(project)], input=typed)
    assert r.exit_code == 0, r.output
    assert msg(warning, max=cfg.ROLE_MAX) in r.output
    added = cfg.load_workspace(saved).member("tools")
    assert added is not None and added.id is not None
    assert added.role != "r" * 501 and added.start_commands == ()


def test_012_manage_and_rub_member_share_exit_codes(locs: paths.Locations, project: Path) -> None:
    """The refusals the CLI reports by exit code: the same code from ``manage`` (contracts/cli.md:
    2 usage, 3 precondition)."""
    cli = CliRunner()
    api = cfg.load_workspace(locs.workspaces / "demo.toml").members[0].path
    cases: list[tuple[list[str], Callable[[], object], str, int, str]] = [
        (["member", "add", str(project / "gone")],
         lambda: manage.add_member(locs, "demo", {"name": "x", "path": str(project / "gone")},
                                   source="board"),
         "path_missing", 3, msg("cli:errors.path_missing", path=project / "gone")),
        (["member", "add", str(api)],
         lambda: manage.add_member(locs, "demo", {"name": "x", "path": str(api)}, source="board"),
         "path_taken", 2, msg("cli:member.path_taken", path=api)),
        (["member", "rm", "api"],  # no lead and no other agent (FR-012)
         lambda: manage.remove_member(locs, "demo", "api", source="board"),
         "no_agents", 3, msg("cli:member.last_member")),
        (["member", "rm", "nobody"],
         lambda: manage.remove_member(locs, "demo", "nobody", source="board"),
         "unknown_member", 2, msg("cli:errors.unknown_member", name="nobody")),
        (["member", "set", "nobody", "--brief", "on"],
         lambda: manage.edit_member(locs, "demo", "nobody", {"brief": True}, source="board"),
         "unknown_member", 2, msg("cli:errors.unknown_member", name="nobody")),
    ]  # fmt: skip
    for args, call, code, exit_code, text in cases:
        err = _manage_refusal(call)
        assert (err.code, err.exit_code) == (code, exit_code), args
        r = cli.invoke(app, args)
        assert r.exit_code == exit_code and text in r.output, (args, r.output)


def test_012_the_last_member_may_go_when_the_lead_is_on(
    locs: paths.Locations, project: Path
) -> None:
    """FR-012's one change, in both: a project with its lead may have no member. The removed
    member's records stay labelled and its name held; the change says it came from the CLI."""
    manage.set_lead(locs, "demo", enabled=True, source="board")
    mid = cfg.load_workspace(locs.workspaces / "demo.toml").members[0].id
    r = CliRunner().invoke(app, ["member", "rm", "api"])
    assert r.exit_code == 0, r.output
    assert cfg.load_workspace(locs.workspaces / "demo.toml").members == ()
    conn = db.connect(locs.database)
    assert [(a.name, a.agent_id) for a in repo.removed_agents(conn, "demo")] == [("api", mid)]
    change = repo.settings_changes(conn, "demo")[0]
    assert (change.key, change.value, change.source) == ("member.remove", {"member": "api"},
                                                         "cli")  # fmt: skip
    err = _manage_refusal(lambda: manage.set_lead(locs, "demo", enabled=False, source="cli"))
    assert err.code == "no_agents"  # nothing left to run
    # data-model.md's keys for the lead's switch, model and Remote Control (FR-028).
    manage.set_lead(locs, "demo", model="opus", source="cli")

    def lead_rc(data: dict[str, object]) -> None:
        cast(dict[str, object], data["lead"])["remote_control"] = True

    manage.change_project(locs, "demo", lead_rc, source="board")
    lead_changes = [(c.key, c.value, c.source) for c in repo.settings_changes(conn, "demo")
                    if c.key.startswith("lead.")]  # fmt: skip
    assert lead_changes == [("lead.remote_control", True, "board"),
                            ("lead.model", {"model": "opus"}, "cli"),
                            ("lead.enabled", {"enabled": True}, "board")]  # fmt: skip


def test_012_stale_saves_and_lead_folder_refusals(locs: paths.Locations, project: Path) -> None:
    """FR-016: a save against an older revision is refused with the project as it is now; a lead
    folder that is missing or one of Rubban's is refused before anything is written."""
    rev = manage.revision_of(locs, "demo")
    manage.edit_member(locs, "demo", "api", {"role": "Backend"}, source="board", revision=rev)
    err = _manage_refusal(lambda: manage.edit_member(
        locs, "demo", "api", {"role": "Other"}, source="board", revision=rev))  # fmt: skip
    assert err.code == "stale" and err.params["revision"] == manage.revision_of(locs, "demo")
    assert err.current is not None and err.current.members[0].role == "Backend"
    assert _manage_refusal(lambda: manage.edit_member(
        locs, "demo", "api", {"name": "x"}, source="board")).code == "bad_field"  # fmt: skip
    for folder, code in ((project / "gone", "lead_folder_missing"),
                         (locs.state, "lead_folder_rubban")):  # fmt: skip
        err = _manage_refusal(lambda f=folder: manage.set_lead(locs, "demo", folder=f,
                                                               source="cli"))  # fmt: skip
        assert err.code == code
    done = manage.set_lead(locs, "demo", folder=project, source="cli")
    assert done.workspace is not None and done.workspace.lead.folder == project.resolve()


def test_012_cli_save_turns_a_config_error_into_its_message(
    locs: paths.Locations, project: Path
) -> None:
    """T002 carry-over: ``cli.common.save`` reports ``lead_folder_rubban`` like any invalid
    definition, never with a traceback; a refusal with no wording of its own shows its code."""
    ws = cfg.load_workspace(locs.workspaces / "demo.toml")
    bad = ws.model_copy(update={"lead": cfg.Lead(folder=locs.state / "x")})
    with pytest.raises(typer.Exit) as exc:
        common.save(locs, bad)
    assert exc.value.exit_code == 3
    with pytest.raises(typer.Exit) as exc:
        common.refused(manage.ManageError("name_held", name="old"))
    assert exc.value.exit_code == 4


def test_012_archived_projects_stay_protected_and_addressable(
    locs: paths.Locations, project: Path
) -> None:
    """T002 carry-over: an archived project's folders still bound where Rubban's folders may be,
    and commands spanning projects see it only when asked."""
    manage.set_lead(locs, "demo", enabled=True, source="cli")
    manage.archive_project(locs, "demo", source="cli")
    assert cfg.list_workspaces(locs) == []
    _locs, names = common.ready_all(locs)
    assert names == []
    _locs, names = common.ready_all(locs, include_archived=True)
    assert names == ["demo"]
    root = cfg.load_workspace(locs.workspaces / "demo.toml").root
    inside = paths.Locations(config=locs.config, state=root / "state", runtime=locs.runtime)
    with pytest.raises(typer.Exit) as exc:
        common.ready_all(inside)
    assert exc.value.exit_code == 3  # the state folder inside the archived project's root
    manage.restore_project(locs, "demo", source="cli")
    assert cfg.list_workspaces(locs) == ["demo"]


def test_012_archiving_the_last_active_agent_without_a_lead_is_refused(
    locs: paths.Locations, project: Path
) -> None:
    """FR-012: an archived agent does not count; archiving the last active one of a project
    with no lead would leave nothing to run (``no_agents``), and nothing is written."""
    manage.add_member(locs, "demo", {"name": "tools", "path": str(project)}, source="cli")
    manage.archive_member(locs, "demo", "tools", source="cli")
    before = (locs.workspaces / "demo.toml").read_bytes()
    err = _manage_refusal(lambda: manage.archive_member(locs, "demo", "api", source="board"))
    assert (err.code, err.exit_code) == ("no_agents", 3)
    err = _manage_refusal(lambda: manage.remove_member(locs, "demo", "api", source="board"))
    assert err.code == "no_agents"
    assert (locs.workspaces / "demo.toml").read_bytes() == before
    manage.restore_member(locs, "demo", "tools", source="cli")
    assert manage.archive_member(locs, "demo", "api", source="board").workspace is not None


def test_012_manage_refuses_while_a_reset_holds_the_barrier(
    locs: paths.Locations, project: Path
) -> None:
    """Research R11: while a reset holds the barrier every project-file write is refused with
    503 ``resetting`` and writes nothing."""
    from rubban.launch import lock

    before = (locs.workspaces / "demo.toml").read_bytes()
    with lock.reset_barrier(locs, "exclusive"):
        err = _manage_refusal(
            lambda: manage.edit_member(locs, "demo", "api", {"role": "x"}, source="cli")
        )
    assert (err.code, err.status) == ("resetting", 503)
    assert (locs.workspaces / "demo.toml").read_bytes() == before


# --- 012 review W1, W2, W4, W6, I7 ---------------------------------------------------------------


def test_012_a_new_project_never_keeps_a_member_id_the_caller_chose(
    locs: paths.Locations, tmp_path: Path
) -> None:
    """Review W1: member ids are minted by Rubban (``with_ids``), never taken from the caller,
    so a new project cannot claim another agent's history through its id."""
    (tmp_path / "proj" / "svc").mkdir(parents=True)
    chosen = "abcdefghijkl"
    done = manage.create_project(locs, {
        "name": "fresh", "root": str(tmp_path / "proj"), "lead": {"enabled": False},
        "members": [{"name": "svc", "path": str(tmp_path / "proj" / "svc"), "id": chosen}],
    }, source="board")  # fmt: skip
    saved = cfg.load_workspace(locs.workspaces / "fresh.toml").members[0]
    assert done.workspace is not None and done.workspace.members[0].id == saved.id
    assert saved.id is not None and saved.id != chosen


def test_012_a_folder_named_through_a_link_is_one_members(
    locs: paths.Locations, project: Path, tmp_path: Path
) -> None:
    """Review W2: a member stored under a link and a new member at the real folder (or the
    other way round) are one folder: ``path_taken``, for an add and a relocation alike."""
    link = tmp_path / "link-to-tools"
    link.symlink_to(project)
    ws = cfg.load_workspace(locs.workspaces / "demo.toml")
    linked = cfg.Member.model_validate({"name": "linked", "path": str(link)})
    cfg.save_workspace(locs, ws.model_copy(update={"members": (*ws.members, linked)}))
    err = _manage_refusal(lambda: manage.add_member(
        locs, "demo", {"name": "tools", "path": str(project)}, source="board"))  # fmt: skip
    assert err.code == "path_taken"
    err = _manage_refusal(lambda: manage.relocate_member(locs, "demo", "api", project,
                                                         source="board"))  # fmt: skip
    assert err.code == "path_taken"
    stored = cfg.load_workspace(locs.workspaces / "demo.toml").member("linked")
    assert stored is not None and stored.path == link  # a stored path is never rewritten


def test_012_a_member_inside_rubbans_own_folders_is_refused(
    locs: paths.Locations, project: Path, tmp_path: Path
) -> None:
    """Review I7: as for the lead's folder, no member may live inside Rubban's config, state
    or runtime folder (Rubban writes there): an add, a relocation and a new project refuse."""
    inside = locs.state / "member-here"
    inside.mkdir()
    before = (locs.workspaces / "demo.toml").read_bytes()
    calls: tuple[Callable[[], object], ...] = (
        lambda: manage.add_member(locs, "demo", {"name": "x", "path": str(inside)},
                                  source="board"),
        lambda: manage.relocate_member(locs, "demo", "api", inside, source="board"),
        lambda: manage.create_project(locs, {
            "name": "other", "root": str(tmp_path / "root"), "lead": {"enabled": False},
            "members": [{"name": "x", "path": str(inside)}]}, source="board"),
    )  # fmt: skip
    for i, call in enumerate(calls):
        err = _manage_refusal(call)
        assert (err.code, err.params.get("reason")) == (
            "unsafe_location", "location_inside_protected_tree"), i  # fmt: skip
    assert (locs.workspaces / "demo.toml").read_bytes() == before
    assert not (locs.workspaces / "other.toml").exists()


def test_012_a_write_that_fails_reserves_no_ticket_prefix(
    locs: paths.Locations, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new project or a prefix change whose file write is refused (``unsafe_location``)
    leaves the prefix free: it was never used by a project that exists (011 FR-003)."""
    real_save = cfg.save_workspace

    def refused(_locs: paths.Locations, ws: cfg.Workspace) -> Path:
        raise paths.UnsafeLocationError("location_inside_protected_tree", ws.root)

    (tmp_path / "proj" / "svc").mkdir(parents=True)

    def new(name: str, prefix: str) -> object:
        return manage.create_project(locs, {
            "name": name, "root": str(tmp_path / "proj"), "tickets": {"prefix": prefix},
            "lead": {"enabled": False},
            "members": [{"name": "svc", "path": str(tmp_path / "proj" / "svc")}],
        }, source="board")  # fmt: skip

    def prefix_to(value: str) -> Callable[[dict[str, object]], None]:
        def change(data: dict[str, object]) -> None:
            cast(dict[str, object], data["tickets"])["prefix"] = value

        return change

    monkeypatch.setattr(cfg, "save_workspace", refused)
    assert _manage_refusal(lambda: new("fresh", "ZZ")).code == "unsafe_location"
    err = _manage_refusal(lambda: manage.change_project(locs, "demo", prefix_to("YY"),
                                                        source="cli"))  # fmt: skip
    assert err.code == "unsafe_location"
    monkeypatch.setattr(cfg, "save_workspace", real_save)
    assert not (locs.workspaces / "fresh.toml").exists()
    conn = db.connect(locs.database)
    try:
        assert repo.prefix_owner(conn, "ZZ") is None and repo.prefix_owner(conn, "YY") is None
    finally:
        conn.close()
    new("other", "ZZ")  # free for a project that does get written
    done = manage.change_project(locs, "other", prefix_to("YY"), source="cli")
    assert done.workspace is not None and done.workspace.ticket_prefix == "YY"


@pytest.mark.parametrize("how", ["archive", "remove"])
def test_012_an_archived_or_removed_project_is_no_longer_running(
    locs: paths.Locations, project: Path, how: str
) -> None:
    """Review W4: with nothing live, archiving or removing a project clears its running marker,
    so it is not listed as running nor kept by `down --all`."""
    from rubban.launch import lock

    manage.set_lead(locs, "demo", enabled=True, source="cli")
    lock.acquire(locs, "demo")  # started once, every session since gone
    assert lock.running(locs) == ["demo"]
    if how == "archive":
        manage.archive_project(locs, "demo", source="cli")
    else:
        manage.remove_project(locs, "demo", source="cli")
    assert lock.running(locs) == []


def test_012_a_refusal_names_the_lead_in_the_readers_words(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Review W6: the lead's protocol name never reaches the reader as is: ``cli:conv.lead``."""
    real = common.msg

    def worded(key: str, /, **params: object) -> str:
        return "<the lead>" if key == "cli:conv.lead" else real(key, **params)

    monkeypatch.setattr(common, "msg", worded)
    for err in (manage.ManageError("project_live", sessions=["api", manage.LEAD]),
                manage.ManageError("agent_live", name=manage.LEAD, threads=[])):  # fmt: skip
        with pytest.raises(typer.Exit):
            common.refused(err)
        out = capsys.readouterr().err
        assert "<the lead>" in out and " lead" not in out.replace("<the lead>", ""), out


def test_012_where_a_refusal_is_never_changes_the_cli_wording(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The board's `loc` and `member` params leave the CLI's text and exit code as they were
    (with a wording of its own, and through ``cli:errors.config_invalid``)."""
    cases = (("member_name_reserved", "members.1.name"), ("member_names_not_unique", ""),
             ("string_too_long", "members.1.role"))  # fmt: skip
    for code, detail in cases:
        outs: list[tuple[str, int]] = []
        for where in ({}, {"loc": "members.1.name", "member": "web"}):
            with pytest.raises(typer.Exit) as exc:
                common.refused(manage.ManageError(code, detail=detail, **where))
            outs.append((capsys.readouterr().err, exc.value.exit_code))
        assert outs[0] == outs[1] and outs[0][0], code


def test_012_a_list_in_a_refusal_is_joined_in_the_readers_words(
    locs: paths.Locations, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Review: names listed in CLI output are joined by ``cli:manage.list_separator`` (the
    Arabic comma in Arabic), never by a separator written in code."""
    real = common.msg

    def worded(key: str, /, **params: object) -> str:
        return " <sep> " if key == "cli:manage.list_separator" else real(key, **params)

    monkeypatch.setattr(common, "msg", worded)
    monkeypatch.setattr(cfg, "list_workspaces", lambda _locs: ["alpha", "beta"])
    live = manage.ManageError("project_live", sessions=["api", "web"])
    for call in (lambda: common.refused(live),
                 lambda: common.resolve_workspace_name(locs, None),
                 lambda: common.resolve_workspace_name(locs, "../elsewhere")):  # fmt: skip
        with pytest.raises(typer.Exit):
            call()
        out = capsys.readouterr().err
        assert "api <sep> web" in out or "alpha <sep> beta" in out, out


# --- 012 T018: `rub folders add|rm|list` (FR-004, contracts/cli.md) ----------------------------


def test_012_rub_folders_adds_lists_and_removes_with_the_boards_rules(
    locs: paths.Locations, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same rules as ``/scan-folders`` (one ``manage`` function each): a relative path is
    taken from the current folder and stored resolved; each change recorded as from the CLI;
    refusals with the board's codes and the CLI's exit codes."""
    from rubban.service import readiness

    cli = CliRunner()
    monkeypatch.chdir(tmp_path)
    r = cli.invoke(app, ["folders", "list"])
    assert r.exit_code == 0 and msg("cli:folders.none") in r.output
    r = cli.invoke(app, ["folders", "add", "tools"])
    stored = repo.canonical_folder(str(project))
    assert r.exit_code == 0 and msg("cli:folders.added", path=stored) in r.output, r.output
    listed = cli.invoke(app, ["folders", "list", "--json"])
    rows = json.loads(listed.output)["folders"]
    assert [(f["path"], f["source"]) for f in rows] == [(stored, "cli")]
    text = cli.invoke(app, ["folders", "list"]).output
    assert msg("cli:folders.item_cli", path=stored, at=rows[0]["added_at"]) in text
    conn = db.connect(locs.database)
    change = repo.settings_changes(conn, "")[0]
    assert (change.key, change.value, change.source) == ("scan_folder.add", {"path": stored}, "cli")
    cases = [
        (["folders", "add", str(tmp_path / "gone")], 3,
         msg("cli:manage.not_a_folder", path=tmp_path / "gone")),
        (["folders", "add", str(locs.state)], 3, msg("cli:manage.rubban_folder", path=locs.state)),
        (["folders", "rm", str(tmp_path / "root")], 2,
         msg("cli:manage.scan_folder_unknown", path=tmp_path / "root")),
    ]  # fmt: skip
    for args, code, text in cases:
        r = cli.invoke(app, args)
        assert (r.exit_code, text in r.output) == (code, True), (args, r.output)
    monkeypatch.setattr(readiness, "folder_state", lambda _p: readiness.FolderState.REFUSED)
    monkeypatch.delenv("TERM_PROGRAM", raising=False)
    monkeypatch.delenv("__CFBundleIdentifier", raising=False)
    root = tmp_path / "root"
    r = cli.invoke(app, ["folders", "add", str(root)])
    assert r.exit_code == 3 and msg("cli:folders.refused_no_app", path=root) in r.output
    monkeypatch.setenv("TERM_PROGRAM", "SomeTerminal.app")
    r = cli.invoke(app, ["folders", "add", str(root)])
    worded = msg("cli:manage.refused_by_system", path=root, hint_app="SomeTerminal.app")
    assert r.exit_code == 3 and worded in r.output, r.output
    r = cli.invoke(app, ["folders", "rm", "tools"])
    assert r.exit_code == 0 and msg("cli:folders.removed", path=stored) in r.output
    assert repo.scan_folders(conn) == []
    assert [c.key for c in repo.settings_changes(conn, "")] == ["scan_folder.rm", "scan_folder.add"]


def test_update_settings_file_validation(tmp_path: Path) -> None:
    locs = paths.Locations(config=tmp_path / "c", state=tmp_path / "s", runtime=tmp_path / "r")
    assert updates.load_settings(locs).check is None  # no file: not asked, so off
    saved = updates.update_settings(locs, lambda s: setattr(s, "check", True))
    assert updates.load_settings(locs) == saved and saved.checks_on()
    updates.settings_path(locs).write_text('check = true\nchannel = "nightly"\n')
    with pytest.raises(cfg.ConfigError) as err:
        updates.load_settings(locs)
    assert err.value.code == "invalid_value" and err.value.detail == "channel"
