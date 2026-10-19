"""The web terminal against a real ttyd and tmux (research R8, E18; FR-050, FR-067, FR-068).

The board proxies to ttyd over its Unix socket; typing reaches the real session; signing out
closes the terminal (4401) and the terminal URL answers 401 afterwards (quickstart V9, locally).
"""

from __future__ import annotations

import asyncio
import json
import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from rubban import paths
from rubban.config import models as cfg
from rubban.launch import tmux
from rubban.service.app import create_app
from rubban.service.terminal import TerminalProxy
from tests.contract.conftest import make_env

BOARD = "http://testserver"

pytestmark = pytest.mark.skipif(shutil.which("ttyd") is None, reason="ttyd is not installed")


def test_terminal_reaches_the_real_session_and_closes_on_sign_out(
    locs: paths.Locations, tmp_path: Path, tmux_socket: str
) -> None:
    e = make_env(locs, tmp_path, cfg.Service.model_validate({"terminal": {"enabled": True}}))
    (tmp_path / "ws" / "api").mkdir(parents=True, exist_ok=True)
    tmux.create_session(
        name="rub_demo_api", workspace="demo", member="api", cwd=tmp_path / "ws" / "api",
        window="claude", argv=["cat"],
    )  # fmt: skip
    proxy = TerminalProxy(locs.runtime, 15)
    e.board.terminal = proxy
    client = TestClient(create_app(e.board), base_url=BOARD)
    csrf = e.login(client=client)
    try:
        page = client.get(f"/term/{e.launch_id}/")
        assert page.status_code == 200 and "<html" in page.text.lower()  # ttyd's own page
        sock = proxy.procs[e.launch_id].socket
        assert Path(sock).parent == locs.runtime  # only reachable inside the 0700 runtime dir

        with client.websocket_connect(
            f"/term/{e.launch_id}/ws", headers={"origin": BOARD}, subprotocols=["tty"]
        ) as ws:
            ws.send_bytes(json.dumps({"AuthToken": "", "columns": 80, "rows": 24}).encode())
            ws.send_bytes(b"0rubban-typed\r")  # ttyd input frame: "0" + keystrokes
            seen = b""
            deadline = time.monotonic() + 10
            while b"rubban-typed" not in seen and time.monotonic() < deadline:
                seen += ws.receive_bytes()
            assert b"rubban-typed" in seen  # echoed by the real session's `cat` via tmux
            assert (
                client.post("/api/v1/auth/logout", headers={"x-rubban-csrf": csrf}).status_code
                == 200
            )
            with pytest.raises(WebSocketDisconnect) as exc:
                while True:
                    ws.receive_bytes()
            assert exc.value.code == 4401
        assert client.get(f"/term/{e.launch_id}/").status_code == 401
    finally:
        asyncio.run(proxy.stop_all())
    assert proxy.procs == {}
