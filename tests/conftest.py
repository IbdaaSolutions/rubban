"""Shared test fixtures: isolated Rubban locations, a fake ``claude`` on PATH, a private tmux."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from rubban import paths

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def locs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[paths.Locations]:
    """Isolated config/state/runtime dirs. Runtime is short (macOS socket path limit)."""
    runtime = Path("/tmp") / f"rubt-{uuid.uuid4().hex[:8]}"
    loc = paths.Locations(config=tmp_path / "config", state=tmp_path / "state", runtime=runtime)
    monkeypatch.setenv("RUBBAN_CONFIG_DIR", str(loc.config))
    monkeypatch.setenv("RUBBAN_STATE_DIR", str(loc.state))
    monkeypatch.setenv("RUBBAN_RUNTIME_DIR", str(loc.runtime))
    prepared = paths.prepare(loc)
    # A free port per test, so the service under test never clashes with a real board.
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    paths.write_private_file(loc.service_config, f"[listen]\nport = {port}\n".encode())
    yield prepared
    shutil.rmtree(runtime, ignore_errors=True)


@pytest.fixture
def fake_claude_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A ``claude`` executable on PATH that runs tests/fixtures/fake_claude.py."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    exe = bindir / "claude"
    exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FIXTURES / "fake_claude.py"}" "$@"\n')
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    return exe


@pytest.fixture
def tmux_socket(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A private tmux server so tests never touch the user's sessions."""
    if shutil.which("tmux") is None:
        pytest.fail("tmux is required for integration tests")
    name = f"rubban-test-{uuid.uuid4().hex[:8]}"
    monkeypatch.setenv("RUBBAN_TMUX_SOCKET", name)
    monkeypatch.setenv("RUBBAN_TMUX_CONF", os.devnull)  # never run the user's tmux.conf
    yield name
    subprocess.run(["tmux", "-L", name, "kill-server"], capture_output=True)
