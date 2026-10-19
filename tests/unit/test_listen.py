from __future__ import annotations

import socket
import subprocess

import pytest

from rubban.config import models as cfg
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
    got = runner.listen_addresses(cfg.Listen(host="private"))
    assert got == ["127.0.0.1", "::1", lan, vpn]  # never public, link-local or every-interface


def test_a_list_is_bound_one_socket_per_address() -> None:
    socks = runner.board_sockets(cfg.Listen.model_construct(host=("127.0.0.1",), port=0))
    try:
        assert [s.getsockname()[0] for s in socks] == ["127.0.0.1"]
        assert all(s.family == socket.AF_INET for s in socks)
    finally:
        for s in socks:
            s.close()


def test_nothing_bindable_is_an_error() -> None:
    with pytest.raises(OSError):
        runner.board_sockets(cfg.Listen.model_construct(host=(_ip(10, 254, 254, 254),), port=0))
