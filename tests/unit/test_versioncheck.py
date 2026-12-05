from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import sys
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from rubban import paths
from rubban import updates as up
from rubban import versioncheck as vc
from rubban.config import models as cfg
from rubban.launch import resumable
from rubban.service import readiness as rd


@pytest.mark.parametrize(
    ("tool", "output", "status"),
    [
        ("claude", "2.1.303 (Claude Code)", vc.Status.OK),
        ("claude", "2.1.304 (Claude Code)", vc.Status.OK),
        ("claude", "2.1.302 (Claude Code)", vc.Status.TOO_OLD),
        ("claude", "2.0.999 (Claude Code)", vc.Status.TOO_OLD),
        ("tmux", "tmux 3.7c", vc.Status.OK),
        ("tmux", "tmux 3.5a", vc.Status.TOO_OLD),
        ("tmux", "tmux next-3.8", vc.Status.OK),
        ("claude", "garbage", vc.Status.UNPARSEABLE),
        ("claude", None, vc.Status.MISSING),
    ],
)
def test_evaluate(tool: str, output: str | None, status: vc.Status) -> None:
    assert vc.evaluate(tool, output).status is status


def test_auth_status_reads_only_logged_in() -> None:
    # Account fields are placeholders; the parser must ignore them entirely.
    payload = {
        "loggedIn": True,
        "authMethod": "claude.ai",
        "email": "person@example.com",
        "orgName": "Example Org",
    }
    assert vc.parse_auth_status(json.dumps(payload)) is vc.SignIn.SIGNED_IN
    assert vc.parse_auth_status(json.dumps({"loggedIn": False})) is vc.SignIn.SIGNED_OUT


@pytest.mark.parametrize("out", ["", "not json", "[]", '{"loggedIn": "yes"}', "{}"])
def test_auth_status_unknown_when_unclear(out: str) -> None:
    assert vc.parse_auth_status(out) is vc.SignIn.UNKNOWN


@pytest.mark.parametrize("capability", sorted(vc.CAPABILITIES))
def test_each_capability_refuses_an_older_or_unknown_cli(capability: str) -> None:
    required = vc.CAPABILITIES[capability]
    older = (*required[:-1], required[-1] - 1)
    assert vc.supports(capability, required)
    assert vc.supports(capability, (*required[:-1], required[-1] + 1))
    assert not vc.supports(capability, older)
    assert not vc.supports(capability, None)


def test_meets_pads_a_shorter_version_with_zeros() -> None:
    """One compare for ``rub doctor`` and the board's footer (``/api/v1/about``)."""
    assert vc.meets((2, 1), (2, 1, 0))
    assert vc.meets((2, 1, 1), (2, 1, 0))
    assert not vc.meets((2, 0, 9), (2, 1, 0))
    assert not vc.meets((2,), (2, 1))


@pytest.mark.parametrize("capability", ["image_path_read", "typed_compact"])
def test_006_capabilities_were_measured_on_2_1_306(capability: str) -> None:
    """006 research R1 (an image named by path is read), R2 (a pasted /compact runs)."""
    assert not vc.supports(capability, (2, 1, 305))
    assert vc.supports(capability, (2, 1, 306))


def test_the_status_line_reading_was_measured_on_2_1_306() -> None:
    """008 research U1: the status-line input and ``--settings`` statusLine, on 2.1.306."""
    assert vc.CAPABILITIES["statusline_usage"] == (2, 1, 306)
    assert not vc.supports("statusline_usage", (2, 1, 305))
    assert not vc.supports("statusline_usage", None)
    assert vc.supports("statusline_usage", (2, 1, 306))


# --- 012 T017: readiness (research R8; FR-025, FR-026) -------------------------------------

_SPY: list[list[str]] = []  # active recorders; empty: the hook does nothing


def _audit(event: str, args: tuple[object, ...]) -> None:
    if _SPY and event in ("open", "os.scandir", "os.listdir") and args:
        target = args[0]
        if isinstance(target, (str, bytes, os.PathLike)):
            _SPY[-1].append(os.fsdecode(target))  # pyright: ignore[reportUnknownArgumentType]


sys.addaudithook(_audit)  # process-wide and permanent, so it records only inside ``_spy``


@contextlib.contextmanager
def _spy() -> Generator[list[str]]:
    seen: list[str] = []
    _SPY.append(seen)
    try:
        yield seen
    finally:
        _SPY.remove(seen)


def _assert_untouched(opened: list[str], claude_dir: Path) -> None:
    root = os.path.realpath(claude_dir)
    bad = [p for p in opened if os.path.realpath(p).startswith(root)]
    assert not bad, f"readiness opened or listed under Claude Code's folder: {bad}"


FIXED = datetime(2026, 10, 23, 9, 30, tzinfo=UTC)


def _fixed() -> datetime:
    return FIXED


def _tool(bindir: Path, name: str, body: str) -> None:
    exe = bindir / name
    exe.write_text(f"#!/bin/sh\n{body}\n")
    exe.chmod(0o755)


@pytest.fixture
def bindir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """PATH holds only this folder: a tool not written here is missing."""
    d = tmp_path / "onlybin"
    d.mkdir()
    monkeypatch.setenv("PATH", str(d))
    return d


def _service(**over: object) -> cfg.Service:
    return cfg.Service.model_validate(over)


def _project(tmp_path: Path, **over: object) -> cfg.Workspace:
    root = tmp_path / "root"
    data: dict[str, object] = {
        "name": "demo",
        "root": str(root),
        "members": [
            {"name": "api", "path": str(root / "api")},
            {"name": "web", "path": str(root / "web")},
        ],
    }
    data.update(over)
    return cfg.Workspace.model_validate(data)


def _checks(report: dict[str, Any], group: str) -> dict[str, dict[str, Any]]:
    g = next(g for g in report["groups"] if g["group"] == group)
    return {c["id"]: c for c in g["checks"]}


def test_readiness_tools_found_too_old_and_missing(locs: paths.Locations, bindir: Path) -> None:
    _tool(bindir, "claude", 'echo "2.1.306 (Claude Code)"')
    _tool(bindir, "tmux", 'echo "tmux 3.5a"')
    report = rd.readiness(locs, _service(), clock=_fixed)
    agents = _checks(report, "agents")
    assert agents["claude"] == {
        "id": "claude",
        "result": "found",
        "found": "2.1.306",
        "needed": "2.1.303",
        "source": "claude --version",
        "checked_at": "2026-10-23T09:30:00+00:00",
    }
    assert agents["tmux"]["result"] == "too_old"
    assert agents["tmux"]["found"] == "3.5" and agents["tmux"]["needed"] == "3.6"
    (bindir / "tmux").unlink()
    gone = _checks(rd.readiness(locs, _service(), clock=_fixed), "agents")["tmux"]
    assert gone["result"] == "missing" and "found" not in gone


def test_readiness_tool_that_hangs_fails_or_babbles_is_unknown(
    locs: paths.Locations, bindir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(rd, "PROBE_TIMEOUT", 0.3)
    _tool(bindir, "claude", "exec /bin/sleep 5")
    _tool(bindir, "tmux", 'echo "no version here"')
    agents = _checks(rd.readiness(locs, _service(), clock=_fixed), "agents")
    assert agents["claude"]["result"] == "unknown" and "found" not in agents["claude"]
    assert agents["tmux"]["result"] == "unknown"
    (bindir / "tmux").chmod(0o644)  # on PATH but not runnable: which() skips it -> missing
    assert _checks(rd.readiness(locs, _service()), "agents")["tmux"]["result"] == "missing"


@pytest.mark.parametrize(
    ("host", "mode"),
    [("127.0.0.1", "loopback"), ("::1", "loopback"), ("private", "private"),
     (["127.0.0.1", "10.0.0.5"], "addresses")],  # private-data: allow (a made-up LAN address)
)  # fmt: skip
def test_readiness_board_listening_mode(
    locs: paths.Locations, bindir: Path, host: object, mode: str
) -> None:
    board = _checks(rd.readiness(locs, _service(listen={"host": host, "port": 8421})), "board")
    assert board["listen"]["mode"] == mode
    assert board["listen"]["source"] == "settings"  # no running service recorded an address
    assert board["listen"]["address"].endswith(":8421/")


def test_readiness_folder_states(
    locs: paths.Locations, tmp_path: Path, bindir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "root"
    (root / "api").mkdir(parents=True)  # present
    (root / "web").mkdir()  # refused by "the system" below
    (root / "locked").mkdir(mode=0o000)  # unreadable
    (root / "afile").write_text("x")  # not a folder: missing
    ws = _project(
        tmp_path,
        members=[
            {"name": "api", "path": str(root / "api")},
            {"name": "web", "path": str(root / "web")},
            {"name": "locked", "path": str(root / "locked")},
            {"name": "gone", "path": str(root / "gone")},
            {"name": "afile", "path": str(root / "afile")},
        ],
    )
    real_scandir = os.scandir

    def tcc(path: Any) -> Any:
        if isinstance(path, (str, Path)) and Path(path) == root / "web":
            raise PermissionError(1, "Operation not permitted")
        return real_scandir(path)

    monkeypatch.setattr(rd.os, "scandir", tcc)
    try:
        report = rd.readiness(locs, _service(), [ws])
    finally:
        (root / "locked").chmod(0o755)
    states = {f["agent"]: f["state"] for f in report["folders"]}
    assert states == {
        "api": "present",
        "web": "refused",
        "locked": "unreadable",
        "gone": "missing",
        "afile": "missing",
        "": "missing",  # the lead's own folder in Rubban's state: not made yet
    }


def test_readiness_seen_before_yes_no_unknown(
    locs: paths.Locations, tmp_path: Path, bindir: Path
) -> None:
    from rubban.cli.init import opened_before

    claude_dir = tmp_path / "claude-config"
    ws = _project(tmp_path)
    for m in ws.members:
        m.path.mkdir(parents=True)
    (claude_dir / "projects" / resumable.encoded(ws.members[0].path)).mkdir(parents=True)
    report = rd.readiness(locs, _service(), [ws], claude_dir=claude_dir)
    seen = {f["agent"]: f["seen_before"] for f in report["folders"]}
    assert seen == {"api": "yes", "web": "no", "": "no"}
    # The same rule as `rub init`'s opened_before.
    assert [opened_before(m.path, claude_dir) for m in ws.members] == [True, False]
    assert {f["source"] for f in report["folders"]} == {"claude_project_history"}
    (claude_dir / "projects").chmod(0o000)  # cannot look: unknown, never "not yet"
    try:
        report = rd.readiness(locs, _service(), [ws], claude_dir=claude_dir)
    finally:
        (claude_dir / "projects").chmod(0o755)
    assert {f["seen_before"] for f in report["folders"]} == {"unknown"}


def test_readiness_lead_folder_and_archived_agents(
    locs: paths.Locations, tmp_path: Path, bindir: Path
) -> None:
    chosen = tmp_path / "leadhere"
    chosen.mkdir()
    ws = _project(
        tmp_path,
        lead={"folder": str(chosen)},
        members=[
            {"name": "api", "path": str(tmp_path / "root" / "api")},
            {"name": "old", "path": str(tmp_path / "root" / "old"),
             "archived_at": "2026-10-01T00:00:00Z"},
        ],
    )  # fmt: skip
    folders = rd.project_folders(locs, [ws])
    assert [(f.agent, f.path) for f in folders] == [
        ("api", tmp_path / "root" / "api"),
        ("", chosen),
    ]
    rubbans = rd.project_folders(locs, [_project(tmp_path)])
    assert rubbans[-1].path == locs.lead_dir("demo")
    no_lead = _project(tmp_path, lead={"enabled": False})
    assert all(f.agent for f in rd.project_folders(locs, [no_lead]))
    archived = _project(tmp_path, archived_at="2026-10-01T00:00:00Z")
    assert rd.project_folders(locs, [archived]) == []


def test_readiness_json_shape_is_stable_and_never_says_trusted(
    locs: paths.Locations, tmp_path: Path, bindir: Path
) -> None:
    _tool(bindir, "claude", 'echo "2.1.306 (Claude Code)"')
    empty = rd.readiness(locs, _service(), clock=_fixed)  # board-only start: no project
    assert empty["folders"] == [] and set(empty) == {"checked_at", "groups", "folders"}
    report = rd.readiness(
        locs, _service(terminal={"enabled": True}), [_project(tmp_path)], clock=_fixed
    )
    text = json.dumps(report)
    assert "trust" not in text.lower()
    assert set(report) == {"checked_at", "groups", "folders"}
    for g in report["groups"]:
        assert set(g) == {"group", "checks"}
        for c in g["checks"]:
            assert {"id", "result", "source", "checked_at"} <= set(c)
            assert c["result"] in {"found", "too_old", "missing", "unknown"}
    assert _checks(report, "board")["listen"].keys() == {
        "id", "result", "mode", "address", "source", "checked_at"
    }  # fmt: skip
    for f in report["folders"]:
        assert set(f) == {
            "project", "agent", "kind", "state", "state_source", "seen_before", "source",
            "observed_at", "checked_at",
        }  # fmt: skip
        assert f["state"] in {"present", "missing", "unreadable", "refused"}
        assert f["seen_before"] in {"yes", "no", "unknown"}
        assert f["checked_at"] == f["observed_at"] == "2026-10-23T09:30:00+00:00"


def _plant_claude_files(claude_dir: Path, ws: cfg.Workspace) -> None:
    """A stand-in Claude Code folder (temporary, never the user's): a credentials-like file, a
    settings file and a project history folder with a transcript in it."""
    hist = claude_dir / "projects" / resumable.encoded(ws.members[0].path)
    hist.mkdir(parents=True)
    (hist / "transcript.jsonl").write_text("{}\n")
    (claude_dir / "credentials-standin.json").write_text("{}")
    (claude_dir / "settings.json").write_text("{}")


def test_readiness_opens_nothing_in_claude_codes_folder(
    locs: paths.Locations, tmp_path: Path, bindir: Path
) -> None:
    claude_dir = tmp_path / "claude-config"
    ws = _project(tmp_path)
    for m in ws.members:
        m.path.mkdir(parents=True)
    _plant_claude_files(claude_dir, ws)
    with _spy() as opened:
        report = rd.readiness(locs, _service(), [ws], claude_dir=claude_dir)
    assert report["folders"][0]["seen_before"] == "yes"
    assert any(p.endswith("api") for p in opened)  # the spy does see the member folder probe
    _assert_untouched(opened, claude_dir)


def test_the_claude_folder_spy_fails_on_a_planted_open(
    locs: paths.Locations, tmp_path: Path, bindir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude_dir = tmp_path / "claude-config"
    ws = _project(tmp_path)
    _plant_claude_files(claude_dir, ws)
    real = rd.seen_before

    def peeking(path: Path, claude: Path | None = None) -> rd.Seen:
        (claude_dir / "settings.json").read_text()  # the planted read
        return real(path, claude)

    monkeypatch.setattr(rd, "seen_before", peeking)
    with _spy() as opened:
        rd.readiness(locs, _service(), [ws], claude_dir=claude_dir)
    with pytest.raises(AssertionError, match="Claude Code's folder"):
        _assert_untouched(opened, claude_dir)


def test_rub_doctor_json_is_the_readiness_report_and_text_words_every_code(
    locs: paths.Locations, tmp_path: Path, bindir: Path
) -> None:
    """T037 (FR-025): `rub doctor --json` is the language-neutral readiness report; the text
    output words every code from the catalogue (a missing key would raise); exit 0 always."""
    from typer.testing import CliRunner

    from rubban.cli import app

    _tool(bindir, "claude", 'echo "1.0.0 (Claude Code)"')  # too old; tmux missing
    (tmp_path / "root" / "api").mkdir(parents=True)
    paths.ensure_private_dir(locs.workspaces)
    (locs.workspaces / "demo.toml").write_text(
        f'schema = 1\nname = "demo"\nroot = "{tmp_path / "root"}"\n'
        f'[[members]]\nname = "api"\npath = "{tmp_path / "root" / "api"}"\n'
        f'[[members]]\nname = "web"\npath = "{tmp_path / "root" / "web"}"\n'
    )
    r = CliRunner().invoke(app, ["doctor", "--json"])
    assert r.exit_code == 0, r.output
    report = json.loads(r.output)
    assert set(report) == {"checked_at", "groups", "folders"}
    assert _checks(report, "agents")["claude"]["result"] == "too_old"
    assert {(f["agent"], f["state"]) for f in report["folders"]} >= {
        ("api", "present"),
        ("web", "missing"),
    }
    r = CliRunner().invoke(app, ["doctor", "-w", "demo"])
    assert r.exit_code == 0, r.output
    assert "too_old" not in r.output and "1.0.0" in r.output and "web" in r.output


# --- 017 app updates (mirrors rust/crates/rubban-core/src/updates.rs tests) ----------------

_ALL = ("Rubban-{v}-macos-arm64.zip", "Rubban-Rust-{v}-macos-arm64.zip",
        "rubban_{v}_amd64.deb", "SHA256SUMS")  # fmt: skip


def _rel(
    tag: str, pre: bool, names: tuple[str, ...], *, size: int = 1000, host: str | None = None
) -> up.Release:
    v = tag.removeprefix("v")
    base = host or f"{up.RELEASES_PAGE}download/{tag}/"
    assets = tuple(up.Asset(n.replace("{v}", v), base + n.replace("{v}", v), size) for n in names)
    return up.Release(tag, False, pre, f"{up.RELEASES_PAGE}tag/{tag}", assets)


def test_choose_offers_only_what_fits() -> None:
    s = up.Settings()
    pre = up.Settings(channel=up.Channel.PRERELEASE)
    skip6 = up.Settings(skipped="0.1.6")
    r6 = _rel("v0.1.6", False, _ALL)
    r7pre = _rel("v0.1.7-beta.1", True, _ALL)
    only_python = _rel("v0.1.6", False, ("Rubban-{v}-macos-arm64.zip", "SHA256SUMS"))
    no_sums = _rel("v0.1.6", False, ("Rubban-Rust-{v}-macos-arm64.zip",))
    big = _rel("v0.1.6", False, _ALL, size=up.MAX_FILE_BYTES + 1)
    elsewhere = _rel("v0.1.6", False, _ALL, host="https://example.invalid/")
    rust, py, clone = up.AppKind.RUST_MACOS, up.AppKind.PYTHON_MACOS, up.AppKind.PYTHON_CLONE
    cases = [
        ("newer", [r6], "0.1.5", s, rust, "0.1.6"),
        ("equal", [r6], "0.1.6", s, rust, None),
        ("local build newer", [r6], "0.2.0", s, rust, None),
        ("skipped", [r6], "0.1.5", skip6, rust, None),
        ("pre on stable", [r6, r7pre], "0.1.5", s, rust, "0.1.6"),
        ("pre on prerelease", [r6, r7pre], "0.1.5", pre, rust, "0.1.7-beta.1"),
        ("no rust file", [only_python], "0.1.5", s, rust, None),
        ("python file", [only_python], "0.1.5", s, py, "0.1.6"),
        ("no sums", [no_sums], "0.1.5", s, rust, None),
        ("too big", [big], "0.1.5", s, rust, None),
        ("not our host", [elsewhere], "0.1.5", s, rust, None),
        ("clone needs no file", [_rel("v0.1.6", False, ("SHA256SUMS",))], "0.1.5", s, clone,
         "0.1.6"),
        ("beta.10 after beta.2", [_rel("v0.1.7-beta.2", True, _ALL),
                                  _rel("v0.1.7-beta.10", True, _ALL)], "0.1.6", pre, rust,
         "0.1.7-beta.10"),
        ("pre tag unflagged on stable", [_rel("v0.1.7-rc.1", False, _ALL)], "0.1.6", s, rust,
         None),
    ]  # fmt: skip
    for name, releases, installed, settings, kind, want in cases:
        offer = up.choose(releases, installed, settings, kind)
        assert (offer.version if offer else None) == want, name
    offer = up.choose([r6], "0.1.5", s, rust)
    assert offer is not None and offer.file_name == "Rubban-Rust-0.1.6-macos-arm64.zip"


def test_verify_refuses_a_changed_file(tmp_path: Path) -> None:
    name = "Rubban-Rust-0.1.6-macos-arm64.zip"
    f = tmp_path / name
    f.write_bytes(b"the app")
    good = up.sha256_file(f)
    assert good is not None
    sums = f"{good}  {name}\n"
    assert up.verify_sha256(f, sums, name, f"sha256:{good}") is None
    f.write_bytes(b"the app, changed")
    assert up.verify_sha256(f, sums, name, None) is up.VerifyError.MISMATCH
    assert up.verify_sha256(f, sums, "other.zip", None) is up.VerifyError.NOT_LISTED


def test_the_desktop_app_knows_how_it_was_installed() -> None:  # 017 T016, research U9
    from rubban.desktop.__main__ import app_kind

    site = "lib/python3.14/site-packages/rubban/__init__.py"
    assert app_kind(Path(f"/Applications/Rubban.app/Contents/Resources/python/{site}")) is \
        up.AppKind.PYTHON_MACOS  # fmt: skip
    assert app_kind(Path(f"/opt/rubban/{site}")) is up.AppKind.PYTHON_DEB
    assert app_kind(Path("/srv/src/rubban/src/rubban/__init__.py")) is up.AppKind.PYTHON_CLONE
    assert app_kind(Path("/opt/rubbanx/rubban/__init__.py")) is up.AppKind.PYTHON_CLONE


def test_notes_are_kept_cut_and_optional() -> None:
    """018 FR-004, as the Rust core's test: cut at a character boundary; 0.1.6 files still read."""
    r = dataclasses.replace(_rel("v0.1.6", False, _ALL), notes="a" * (up.MAX_NOTES_BYTES - 1) + "é")
    o = up.choose([r], "0.1.5", up.Settings(), up.AppKind.RUST_MACOS)
    assert o is not None and o.notes is not None
    assert (len(o.notes.encode()), o.notes_cut) == (up.MAX_NOTES_BYTES - 1, True)
    old = {"installed": "0.1.6", "app": "rust-macos", "can_install": True,
           "offered": {"version": "0.1.7", "prerelease": False, "notes_url": "u"},
           "install": {"state": "failed", "reason": "download", "version": "0.1.7"}}  # fmt: skip
    st = up.state_from_json(old)
    assert st is not None and st.offered is not None and st.install is not None
    assert (st.offered.notes, st.install.step) == (None, None)
