"""Rubban's launch settings beside a project's own, on the real CLI. Two tests:

- ``test_project_and_rubban_hooks_both_fire`` (FR-025, research E10): a Stop hook given with
  ``--settings`` runs alongside the project's own Stop hook from its ``.claude/settings.json``,
  in one ``claude -p`` turn; each writes its own log line.
- ``test_a_project_status_line_shows_through_rubbans_wrapper`` (008 T116, research U10): with
  Rubban's status-line wrapper in ``--settings`` and the project's own status line found as the
  owner's command, the project's output is on the session's screen unchanged and a reading with
  only the U3 fields (no path) reaches a stand-in ingest socket. It runs an interactive session
  in a private tmux server, as ``-p`` never shows a status line.

Host-only (marked `host`): runs the user's signed-in `claude` in a throwaway folder under
pytest's tmp_path. Run with: uv run pytest -m host
"""

from __future__ import annotations

import contextlib
import json
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import pytest

from rubban.launch import settings
from rubban.service.reconcile import match_trust_dialog
from tests.host.claude_probe import purged


@pytest.mark.skipif(shutil.which("claude") is None, reason="claude not installed")
def test_project_and_rubban_hooks_both_fire(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    project_log, rubban_log = tmp_path / "project.log", tmp_path / "rubban.log"
    (proj / ".claude" / "settings.json").write_text(
        json.dumps({"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": f"echo project >> {project_log}"}]}]}})
    )  # fmt: skip
    hook = {"type": "command", "command": f"echo rubban >> {rubban_log}", "async": True}
    ours = {"hooks": {"Stop": [{"hooks": [hook]}]}}
    r = subprocess.run(
        ["claude", "-p", "--model=haiku", f"--settings={json.dumps(ours)}", "reply ok"],
        cwd=proj, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    time.sleep(2)  # the async hook finishes after the turn
    assert project_log.read_text().strip() == "project"
    assert rubban_log.read_text().strip() == "rubban"


class _Listener:
    """A stand-in for the service's ingest socket: keeps every line it is sent."""

    def __init__(self, path: Path) -> None:
        self.lines: list[bytes] = []
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(str(path))
        self.sock.listen(16)
        self.sock.settimeout(0.2)
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        while not self.done.is_set():
            try:
                conn, _ = self.sock.accept()
            except TimeoutError:
                continue
            with conn:
                conn.settimeout(1)
                data = b""
                with contextlib.suppress(OSError):
                    while chunk := conn.recv(65536):
                        data += chunk
                self.lines += [line for line in data.splitlines() if line.strip()]

    def close(self) -> None:
        self.done.set()
        self.thread.join(2)
        self.sock.close()


@pytest.mark.skipif(
    shutil.which("claude") is None or shutil.which("tmux") is None,
    reason="claude or tmux not installed",
)
def test_a_project_status_line_shows_through_rubbans_wrapper(tmp_path: Path) -> None:
    """T116 (U10): the owner's status line output is on the session's screen unchanged, and a
    reading with only the U3 fields reaches the socket."""
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    (proj / ".claude" / "settings.json").write_text(json.dumps(
        {"statusLine": {"type": "command", "command": "printf OWNER-MARKER-%s ok"}}))  # fmt: skip
    owner = settings.owner_status_line(proj, tmp_path / "no-user-config",
                                       managed_path=tmp_path / "no-managed.json")  # fmt: skip
    assert (owner.outcome, owner.layer) == ("command", "project")
    # AF_UNIX paths are short (104 bytes on macOS): a fresh folder under the system temp dir.
    sock_dir = Path(tempfile.mkdtemp(prefix="rb-"))
    sock = sock_dir / "s"
    assert len(str(sock)) < 100
    listener = _Listener(sock)
    command = settings.status_command(socket=sock, token="t0k-probe", launch="probe-launch",
                                      owner=owner.command)  # fmt: skip
    ours = tmp_path / "rubban.settings.json"
    ours.write_text(json.dumps({"statusLine": settings.status_line_entry(command, owner)}))
    server = f"rb-probe-{sock_dir.name}"
    tmux = ["tmux", "-L", server]
    screen = ""
    try:
        with purged(proj):
            subprocess.run(
                [*tmux, "new-session", "-d", "-s", "probe", "-x", "200", "-y", "50", "-c",
                 str(proj), f"claude --model=haiku --settings={ours}"],
                check=True,
            )  # fmt: skip
            trusted = False
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                time.sleep(1)
                screen = subprocess.run([*tmux, "capture-pane", "-p", "-t", "probe"],
                                        capture_output=True, text=True).stdout  # fmt: skip
                if not trusted and match_trust_dialog(screen):
                    # The maintainer's own throwaway folder under pytest's tmp_path: the run
                    # stands in for the user trusting it. Never a permission prompt.
                    # Its cursor starts on "No, exit" (measured 2.1.306): move to "Yes" first.
                    subprocess.run([*tmux, "send-keys", "-t", "probe", "Down"], check=True)
                    time.sleep(0.5)
                    subprocess.run([*tmux, "send-keys", "-t", "probe", "Enter"], check=True)
                    trusted = True
                if "OWNER-MARKER-ok" in screen and listener.lines:
                    break
    finally:
        subprocess.run([*tmux, "kill-server"], capture_output=True, check=False)
        listener.close()
        shutil.rmtree(sock_dir, ignore_errors=True)
    assert "OWNER-MARKER-ok" in screen, screen
    assert listener.lines, "no reading reached the socket"
    env = json.loads(listener.lines[0])
    assert (env["kind"], env["launch"], env["token"]) == ("statusline", "probe-launch",
                                                          "t0k-probe")  # fmt: skip
    for line in listener.lines:
        assert str(proj) not in line.decode() and str(tmp_path) not in line.decode()
