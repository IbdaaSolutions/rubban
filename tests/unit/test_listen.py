from __future__ import annotations

import plistlib
import socket
import subprocess
from pathlib import Path

import pytest

import rubban
from rubban import autostart, hostos, paths
from rubban.config import models as cfg
from rubban.config import service_file
from rubban.service import runner


def _ip(*parts: int) -> str:
    return ".".join(str(p) for p in parts)  # synthetic addresses, so no literal IP is committed


def test_private_means_loopback_and_every_private_address(monkeypatch: pytest.MonkeyPatch) -> None:
    lan, vpn, public = _ip(10, 1, 2, 3), _ip(100, 64, 0, 9), _ip(8, 8, 4, 4)
    link_local = ":".join(["fe80", "", "1"])
    out = "\n".join([
        "lo0: flags=8049<UP,LOOPBACK>", "\tinet 127.0.0.1 netmask 0xff000000",
        "\tinet6 ::1 prefixlen 128", f"\tinet6 {link_local}%lo0 prefixlen 64 scopeid 0x1",
        "en0: flags=8863<UP>", f"\tinet {lan} netmask 0xffffff00",
        "en1: flags=8863<UP>", f"\tinet {public} netmask 0xffffff00",
        "utun4: flags=8051<UP>", f"\tinet {vpn} --> {vpn} netmask 0xffffffff",
    ])  # fmt: skip
    monkeypatch.setattr(
        runner.subprocess, "run",
        lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=out, stderr=""),
    )  # fmt: skip
    monkeypatch.setattr(hostos, "MACOS", True)  # this is ifconfig's output (Linux reads `ip`)
    got = runner.listen_addresses(cfg.Listen(host="private"))
    assert got == ["127.0.0.1", "::1", lan, vpn]  # never public, link-local or every-interface


def test_a_list_is_bound_one_socket_per_address() -> None:
    absent = _ip(10, 254, 254, 254)  # private, but no interface of this computer has it
    failed: list[tuple[str, int]] = []
    listen = cfg.Listen.model_construct(host=("127.0.0.1", absent), port=0)
    socks = runner.board_sockets(listen, failed)
    try:
        assert [s.getsockname()[0] for s in socks] == ["127.0.0.1"]
        assert all(s.family == socket.AF_INET for s in socks)
        assert failed == [(absent, 0)]  # recorded: what the board reports as missing
    finally:
        for s in socks:
            s.close()


def test_nothing_bindable_is_an_error() -> None:
    with pytest.raises(OSError):
        runner.board_sockets(cfg.Listen.model_construct(host=(_ip(10, 254, 254, 254),), port=0))


def test_settings_edits_keep_comments_and_refuse_a_public_listener(tmp_path: Path) -> None:
    """015 research D8: an edit keeps the user's comments; an invalid one writes nothing."""
    path = tmp_path / "rubban.toml"
    path.write_text("# my notes\nschema = 1\n\n[listen]\n# loopback for now\nport = 8420\n")
    svc = service_file.update(path, lambda doc: service_file.edit_list(
        doc, "trusted_proxies", _ip(192, 0, 2, 2), add=True))  # fmt: skip
    assert svc.trusted_proxies == (_ip(192, 0, 2, 2),) and "# loopback for now" in path.read_text()
    before = path.read_text()
    with pytest.raises(cfg.ConfigError) as err:
        service_file.update(path, lambda doc: service_file.set_listen(doc, _ip(0, 0, 0, 0), 8420))
    assert err.value.code == "listen_host_not_private" and path.read_text() == before


@pytest.mark.parametrize("mac", [True, False])
def test_the_login_job_restarts_crashes_only_and_never_stops_agents(  # type: ignore[no-untyped-def]
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mac: bool
) -> None:
    """015 FR-011 to FR-013 (research D5): the job's own rules, and only Rubban's file removed."""
    monkeypatch.setattr(hostos, "MACOS", mac)
    monkeypatch.setattr(hostos, "LINUX", not mac)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    ran = lambda argv: subprocess.CompletedProcess(argv, 0, "", "")  # noqa: E731
    monkeypatch.setattr(autostart, "_run", ran)
    reg = autostart.server_registration(locs)
    assert reg.command[1:] == ["-P", "-m", "rubban.service"]
    if mac:
        job = plistlib.loads(reg.content)
        assert job["KeepAlive"] == {"SuccessfulExit": False} and job["AbandonProcessGroup"] is True
        assert job["ProgramArguments"] == reg.command and job["EnvironmentVariables"]["PATH"]
    else:
        unit = reg.content.decode()
        assert "Restart=on-failure" in unit and "KillMode=process" in unit
        assert f"ExecStart={reg.command[0]} -P -m rubban.service" in unit
    reg.file.parent.mkdir(parents=True)
    reg.file.write_bytes(b"not Rubban's")
    with pytest.raises(autostart.NotOursError):
        autostart.disable_server()
    assert reg.file.read_bytes() == b"not Rubban's"  # someone else's file is left alone
    reg.file.write_bytes(reg.content)
    assert autostart.disable_server() and not reg.file.exists()


def test_the_app_tells_its_own_server_from_another_installs(
    locs: paths.Locations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """015 FR-001a: the desktop app controls only a server its own interpreter runs; another
    install's server (or one from before 015, which records no interpreter) is named as such."""
    import json
    import os
    import sys

    monkeypatch.setattr(runner, "running_pid", lambda _locs: 4242)
    locs.state.mkdir(parents=True, exist_ok=True)

    def record(**extra: object) -> None:
        runner.addresses_file(locs).write_text(json.dumps({"pid": 4242, "addresses": [], **extra}))

    record(version=rubban.__version__, python=os.path.abspath(sys.executable))
    assert runner.foreign_version(locs) is None
    record(
        version="0.0.1", python=os.path.abspath(sys.executable)
    )  # this install, before an upgrade
    assert runner.foreign_version(locs) == "0.0.1"
    record(version="0.0.1", python="/elsewhere/bin/python3")
    assert runner.foreign_version(locs) == "0.0.1"
    record()
    assert runner.foreign_version(locs) == "unknown"


def test_removing_a_peer_matches_what_is_saved_however_it_is_written(tmp_path: Path) -> None:
    """015 review: unblock and untrust remove the saved entry in any spelling, and untrust also
    a saved range that trusts the address; nothing matching writes nothing."""
    path = tmp_path / "rubban.toml"
    path.write_text('trusted_proxies = ["192.0.2.0/24", "198.51.100.7"]\n'
                    '[access]\nblocked = ["2001:db8:0:0:0:0:0:2"]\n')  # fmt: skip
    unblock = service_file.removal_matches("2001:db8::2", ranges=False)
    svc = service_file.update(path, lambda doc: service_file.remove_matching(
        doc, "blocked", unblock, section="access"))  # fmt: skip
    assert svc.access.blocked == ()
    untrust = service_file.removal_matches("192.0.2.2", ranges=True)
    svc = service_file.update(path, lambda doc: service_file.remove_matching(
        doc, "trusted_proxies", untrust))  # fmt: skip
    assert svc.trusted_proxies == ("198.51.100.7",)
    before = path.read_text()
    with pytest.raises(cfg.ConfigError):
        service_file.update(path, lambda doc: service_file.remove_matching(
            doc, "trusted_proxies", untrust))  # fmt: skip
    assert path.read_text() == before
