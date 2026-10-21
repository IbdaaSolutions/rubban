"""contracts/hook-ingest.md: the generated --settings file."""

from __future__ import annotations

import json
import shlex
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from rubban import paths
from rubban.launch import settings


def test_settings_file_matches_contract(locs: paths.Locations) -> None:
    excl = [Path("/w/CLAUDE.md"), Path("/w/CLAUDE.local.md")]
    target = settings.write(locs, workspace="demo", member="api", excludes=excl, token="t0k")
    data = json.loads(target.read_text())
    # Nothing else: no permissions, no inbound policy. Two display settings Rubban asks for
    # (that they outrank the user's own is INFERRED from the documented general order, not
    # measured for these keys; Rubban reads the pane for truth): the classic renderer, because
    # Rubban reads the pane's scrollback (Remote Control link, dialog check before typing), and
    # Remote Control exactly as this launch chose (D-27; per launch: test_up_down.py).
    assert set(data) == {"claudeMdExcludes", "hooks", "tui", "remoteControlAtStartup"}
    assert data["tui"] == "default"
    assert data["remoteControlAtStartup"] is False
    assert data["claudeMdExcludes"] == ["/w/CLAUDE.md", "/w/CLAUDE.local.md"]
    assert set(data["hooks"]) == set(settings.EVENTS)
    assert len(settings.EVENTS) == 12
    for event, matchers in data["hooks"].items():
        assert len(matchers) == 1, event
        (hook,) = matchers[0]["hooks"]
        assert hook["type"] == "command"
        assert hook["async"] is True
        assert "rubban.hookfwd" in hook["command"]
        assert str(locs.ingest_socket) in hook["command"]
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert target.is_relative_to(locs.state)


def test_settings_never_contain_permission_keys(locs: paths.Locations) -> None:
    text = settings.write(
        locs, workspace="demo", member="api", excludes=[], token="t0k"
    ).read_text()
    for forbidden in ("permissions", "crossSessionInbound", "defaultMode", "bypass", "allow"):
        assert forbidden not in text


# --- 008: the status line (research U2) ------------------------------------------------------

LAUNCH = "01a15668-eac2-72fe-afa0-c2183fec0a5e"
OWNER = settings.OwnerStatusLine("command", command="printf here")


def _status_write(
    locs: paths.Locations, owner: settings.OwnerStatusLine | None
) -> dict[str, object]:
    target = settings.write(locs, workspace="demo", member="api", excludes=[], token="t0k",
                            launch=LAUNCH, status_line=owner)  # fmt: skip
    return json.loads(target.read_text())


def test_the_status_line_is_one_more_key_and_no_permission_key(locs: paths.Locations) -> None:
    data = _status_write(locs, settings.OwnerStatusLine("none"))
    assert set(data) == {"claudeMdExcludes", "hooks", "tui", "remoteControlAtStartup",
                         "statusLine"}  # fmt: skip
    line = data["statusLine"]
    assert isinstance(line, dict)
    assert set(line) == {"type", "command"} and line["type"] == "command"
    argv = shlex.split(str(line["command"]))
    assert argv[:3] == [sys.executable, "-m", "rubban.statusfwd"]
    assert argv[3:] == ["--socket", str(locs.ingest_socket), "--token=t0k", f"--launch={LAUNCH}"]
    text = json.dumps(data)
    for forbidden in ("permissions", "crossSessionInbound", "defaultMode", "bypass", "allow"):
        assert forbidden not in text


@pytest.mark.parametrize("outcome", ["off", "unsupported", "managed"])
def test_no_status_line_when_the_owner_turned_it_off_or_it_cannot_be_kept(
    locs: paths.Locations, outcome: str
) -> None:
    assert "statusLine" not in _status_write(locs, settings.OwnerStatusLine(outcome))
    assert "statusLine" not in _status_write(locs, None)  # too old a Claude Code


def test_only_validated_padding_and_refresh_interval_are_copied(locs: paths.Locations) -> None:
    good = settings.OwnerStatusLine("command", command="x", padding=0, refresh_interval=3600)
    line = _status_write(locs, good)["statusLine"]
    assert isinstance(line, dict) and (line["padding"], line["refreshInterval"]) == (0, 3600)


METACHARACTERS = [
    "echo $(whoami) `id` \"$HOME\" 'single' ; echo two && echo three | cat",
    "printf 'a\\nb'\necho second-line",
    "--looks-like-a-flag",
    "echo \\$NOT_EXPANDED; echo '\\''",
    "cat <<'X'\nheredoc $(no)\nX",
]


@pytest.mark.parametrize("owner", METACHARACTERS)
def test_an_owner_command_round_trips_and_reaches_sh_byte_for_byte(
    locs: paths.Locations, owner: str, tmp_path: Path
) -> None:
    """C3: one argv element, never expanded by the outer shell; ``sh -c`` gets it unchanged."""
    command = settings.status_command(
        socket=locs.ingest_socket, token="-t0k", launch=LAUNCH, owner=owner
    )
    argv = shlex.split(command)
    assert argv[-1] == f"--owner-command={owner}"
    assert shlex.join(argv) == command
    # What sh receives: a stand-in shell records its argument, run by the real outer shell.
    seen = tmp_path / "seen"
    stub = tmp_path / "sh"
    stub.write_text(f"#!/bin/sh\nprintf '%s' \"$2\" > {seen}\n")
    stub.chmod(0o700)
    probe = (f"import sys; from rubban import statusfwd; statusfwd.SHELL = {str(stub)!r};"
             " sys.argv = ['statusfwd', *sys.argv[1:]]; statusfwd.main()")  # fmt: skip
    shell_command = shlex.join([sys.executable, "-c", probe, *argv[3:]])
    subprocess.run(shell_command, shell=True, input=b"{}", capture_output=True, timeout=20)
    assert seen.read_bytes() == owner.encode()


# The U2 precedence table: (managed, local, project, user) -> outcome. A layer is "absent" (no
# file), "nokey" (a file without the key), "bad" (malformed) or a statusLine value.
CMD = {"type": "command", "command": "printf user"}
LOCAL_CMD = {"type": "command", "command": "printf local"}
ABSENT, NOKEY, BAD = "absent", "nokey", "bad"
PRECEDENCE: list[tuple[object, object, object, object, str, str | None]] = [
    (ABSENT, ABSENT, ABSENT, ABSENT, "none", None),
    (ABSENT, ABSENT, ABSENT, CMD, "command", "printf user"),
    (ABSENT, None, ABSENT, CMD, "off", None),  # null in local over a command in user (C4)
    (ABSENT, False, ABSENT, CMD, "off", None),
    (ABSENT, NOKEY, None, CMD, "off", None),
    (ABSENT, LOCAL_CMD, CMD, CMD, "command", "printf local"),
    (ABSENT, NOKEY, NOKEY, CMD, "command", "printf user"),
    (ABSENT, BAD, ABSENT, CMD, "command", "printf user"),  # malformed counts as no key
    (ABSENT, ABSENT, {"type": "static", "text": "x"}, CMD, "unsupported", None),
    (ABSENT, "printf str", ABSENT, ABSENT, "unsupported", None),
    (ABSENT, {"type": "command", "command": ""}, ABSENT, ABSENT, "unsupported", None),
    (ABSENT, {"type": "command", "command": 5}, ABSENT, CMD, "unsupported", None),
    (CMD, ABSENT, ABSENT, ABSENT, "managed", None),
    (None, LOCAL_CMD, ABSENT, ABSENT, "managed", None),  # managed has the key: it decides
    (NOKEY, LOCAL_CMD, ABSENT, ABSENT, "command", "printf local"),
    (BAD, ABSENT, ABSENT, CMD, "command", "printf user"),
]


def _layer(path: Path, value: object) -> None:
    if value == ABSENT:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if value == BAD:
        path.write_text("{not json")
    elif value == NOKEY:
        path.write_text(json.dumps({"theme": "dark"}))
    else:
        path.write_text(json.dumps({"statusLine": value}))


@pytest.mark.parametrize(("managed", "local", "project", "user", "outcome", "command"), PRECEDENCE)
def test_owner_status_line_precedence(
    tmp_path: Path, managed: object, local: object, project: object, user: object,
    outcome: str, command: str | None, caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    folder, config = tmp_path / "member", tmp_path / "claude-config"
    folder.mkdir()
    _layer(tmp_path / "managed-settings.json", managed)
    _layer(folder / ".claude" / "settings.local.json", local)
    _layer(folder / ".claude" / "settings.json", project)
    _layer(config / "settings.json", user)
    found = settings.owner_status_line(folder, config, tmp_path / "managed-settings.json")
    assert (found.outcome, found.command) == (outcome, command)
    if BAD in (managed, local, project, user):
        assert "unreadable" in caplog.text


@pytest.mark.parametrize(
    ("extra", "padding", "refresh"),
    [
        ({"padding": 2, "refreshInterval": 5}, 2, 5),
        ({"padding": 11, "refreshInterval": 0}, None, None),
        ({"padding": -1, "refreshInterval": 3601}, None, None),
        ({"padding": True, "refreshInterval": 2.5}, None, None),
        ({"padding": "2", "refreshInterval": "5"}, None, None),
    ],
)
def test_owner_padding_and_refresh_are_validated(
    tmp_path: Path, extra: dict[str, object], padding: int | None, refresh: int | None
) -> None:
    folder = tmp_path / "member"
    _layer(folder / ".claude" / "settings.json", CMD | extra)
    found = settings.owner_status_line(folder, tmp_path / "cfg", tmp_path / "managed.json")
    assert (found.padding, found.refresh_interval) == (padding, refresh)


def test_the_launch_records_what_the_status_line_decided() -> None:
    owner = settings.OwnerStatusLine
    assert settings.statusline_state(None) == "too_old"
    assert settings.statusline_state(owner("none")) == "installed"
    assert settings.statusline_state(owner("command", command="x")) == "installed"
    assert settings.statusline_state(owner("off")) == "owner_off"
    assert settings.statusline_state(owner("unsupported")) == "owner_unsupported"
    assert settings.statusline_state(owner("managed")) == "managed"


SECRET_OWNER = "API_KEY=sk-not-real-0123 my-statusline --token hunter2"  # may embed a secret


@pytest.mark.parametrize(
    ("owner", "state", "shown"),
    [
        (
            settings.OwnerStatusLine("command", command=SECRET_OWNER, layer="project"),
            "installed",
            {"outcome": "command", "layer": "project"},
        ),
        (settings.OwnerStatusLine("none"), "installed", {"outcome": "none", "layer": None}),
        (
            settings.OwnerStatusLine("off", layer="local"),
            "owner_off",
            {"outcome": "off", "layer": "local"},
        ),
        (
            settings.OwnerStatusLine("unsupported", layer="user"),
            "owner_unsupported",
            {"outcome": "unsupported", "layer": "user"},
        ),
        (
            settings.OwnerStatusLine("managed", layer="managed"),
            "managed",
            {"outcome": "managed", "layer": "managed"},
        ),
        (None, "too_old", {"outcome": "too_old", "layer": None}),
        (None, None, {"outcome": "started_before", "layer": None}),  # before 008
    ],
)
def test_show_config_gives_the_status_line_outcome_and_layer_never_the_command(
    locs: paths.Locations, owner: settings.OwnerStatusLine | None, state: str | None,
    shown: dict[str, object], caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    """`rub status --show-config`: the owner's command may embed a secret, so only what was
    decided and the layer it came from are kept beside the launch and shown (JSON: just those
    two), never the command text."""
    from rubban.cli import session
    from rubban.config import models as cfg
    from rubban.store import db, repo

    target = settings.write(locs, workspace="demo", member="api", excludes=[], token="t0k",
                            launch=LAUNCH, status_line=owner)  # fmt: skip
    record = settings.status_line_record(target)
    if owner is not None:
        assert stat.S_IMODE(record.stat().st_mode) == 0o600 and record.is_relative_to(locs.state)
        assert "hunter2" not in record.read_text()
    else:
        assert not record.exists()
    conn = db.connect(locs.database)
    ws = cfg.Workspace.model_validate({"name": "demo", "root": str(locs.config), "members": [
        {"name": "api", "path": str(locs.config)}]})  # fmt: skip
    lid = repo.record_launch(
        conn, workspace="demo", member="api", kind="member_session", tmux_session="rub_demo_api",
        tmux_window="claude", argv=["claude", "--settings", str(target)],
        settings_path=str(target), cwd=str(locs.config),
    )  # fmt: skip
    conn.execute("UPDATE launch_record SET statusline = ? WHERE id = ?", (state, lid))
    lch = repo.get_launch(conn, lid)
    assert lch is not None
    out = session._config_json(ws, lch)  # pyright: ignore[reportPrivateUsage]
    assert out["status_line"] == shown
    assert "hunter2" not in json.dumps(out) and "hunter2" not in caplog.text
    # The text form: one "status line:" row with the outcome and its layer in words.
    from rubban.messages import msg

    text = session._status_line_text(lch)  # pyright: ignore[reportPrivateUsage]
    layer = shown["layer"]
    words = msg(f"cli:status.status_line_layer.{layer}") if layer in LAYER_WORDS else ""
    want = msg(f"cli:status.status_line.{shown['outcome']}", layer=words, version="2.1.306")
    assert text == want
    assert text.startswith("    status line: ") and "{{" not in text and "hunter2" not in text
    if layer in LAYER_WORDS:
        assert words in text
    if shown["outcome"] == "too_old":
        assert "2.1.306" in text
    conn.close()


LAYER_WORDS = ("local", "project", "user")  # the layers named in words; managed has its own line


@pytest.mark.parametrize(
    ("state", "record"),
    [
        ("owner_off", None),  # its record is gone: off, from an unknown layer
        ("owner_unsupported", None),
        ("installed", {"outcome": "command", "layer": None}),
        ("installed", {"outcome": "command", "layer": "managed"}),
    ],
)
def test_show_config_never_shows_a_question_mark_for_an_unknown_layer(
    locs: paths.Locations, state: str, record: dict[str, object] | None
) -> None:
    """An outcome that names its layer, with the layer not known in words: the ``unknown``
    line, never a literal "?"."""
    from rubban.cli import session
    from rubban.messages import msg
    from rubban.store import db, repo

    target = locs.state / "settings.json"
    if record is not None:
        settings.status_line_record(target).parent.mkdir(parents=True, exist_ok=True)
        settings.status_line_record(target).write_text(json.dumps(record))
    conn = db.connect(locs.database)
    lid = repo.record_launch(
        conn, workspace="demo", member="api", kind="member_session", tmux_session="rub_demo_api",
        tmux_window="claude", argv=["claude"], settings_path=str(target), cwd=str(locs.config),
    )  # fmt: skip
    conn.execute("UPDATE launch_record SET statusline = ? WHERE id = ?", (state, lid))
    lch = repo.get_launch(conn, lid)
    assert lch is not None
    text = session._status_line_text(lch)  # pyright: ignore[reportPrivateUsage]
    assert text == msg("cli:status.status_line.unknown") and "?" not in text
    conn.close()


def test_show_config_says_unknown_when_the_record_is_gone(locs: paths.Locations) -> None:
    """A record removed or damaged since launch is "unknown", never a guess and never a crash."""
    owner = settings.OwnerStatusLine("command", command="x", layer="user")
    target = settings.write(locs, workspace="demo", member="api", excludes=[], token="t0k",
                            launch=LAUNCH, status_line=owner)  # fmt: skip
    record = settings.status_line_record(target)
    for damage in ("{not json", '["command"]', '{"outcome": "yes", "layer": "/etc"}'):
        record.write_text(damage)
        assert settings.shown_status_line("installed", str(target)) == {
            "outcome": "unknown", "layer": None}  # fmt: skip
    record.unlink()
    assert settings.shown_status_line("installed", str(target)) == {
        "outcome": "unknown", "layer": None}  # fmt: skip
    assert settings.shown_status_line("owner_off", None) == {"outcome": "off", "layer": None}
