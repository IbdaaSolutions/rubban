"""Run a real Rubban service over a seeded demo harbour, for board end-to-end tests.

    python tests/fixtures/board_demo.py --port 8432

Everything lives in a throwaway temp folder and a private tmux server; nothing touches the
user's real Rubban config, sessions or tmux. Users: ``owner`` and ``brother``, both with the
password in ``DEMO_PASSWORD``. One session per lane. Each session just reads its input, so text
typed or sent from the board shows exactly once, through the terminal's echo. When
``RUBBAN_E2E_INFO`` names a file, the hook socket and spool paths are written there, so
end-to-end tests can drive live state through the real ``rub-hook`` forwarder. Each session
``<name>`` is bound to Claude session ``demo-<name>``.
"""

from __future__ import annotations

import argparse
import atexit
import datetime as dt
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DEMO_PASSWORD = "demo-password-123"  # test-only credential for a throwaway local service
# Each demo session only reads its input: the terminal's own echo shows what is typed or sent,
# once, as it is typed (a `cat` would print every line a second time).
SILENT_READER = "while IFS= read -r _line; do :; done"


def _reap_stale_demos() -> None:
    """A demo killed by a signal never runs its cleanup: stop tmux servers of dead demos."""
    tmp = Path(os.environ.get("TMUX_TMPDIR", "/tmp")) / f"tmux-{os.getuid()}"
    for sock in tmp.glob("rubban-e2e-*"):
        pid = sock.name.removeprefix("rubban-e2e-")
        if not pid.isdigit():
            continue
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            subprocess.run(
                ["tmux", "-L", sock.name, "kill-server"], capture_output=True, check=False
            )
            sock.unlink(missing_ok=True)
        except PermissionError:
            pass


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8432)
    ap.add_argument("--terminal", action="store_true", help="enable the web terminal (needs ttyd)")
    ap.add_argument("--composer", action="store_true", help="enable typing into sessions")
    args = ap.parse_args()

    base = Path(tempfile.mkdtemp(prefix="rubban-e2e-"))
    sock = f"rubban-e2e-{os.getpid()}"
    os.environ.update(
        RUBBAN_CONFIG_DIR=str(base / "cfg"),
        RUBBAN_STATE_DIR=str(base / "state"),
        RUBBAN_RUNTIME_DIR=f"/tmp/rube2e-{os.getpid()}",
        RUBBAN_TMUX_SOCKET=sock,
    )

    def cleanup() -> None:
        subprocess.run(["tmux", "-L", sock, "kill-server"], capture_output=True, check=False)
        shutil.rmtree(base, ignore_errors=True)
        shutil.rmtree(os.environ["RUBBAN_RUNTIME_DIR"], ignore_errors=True)

    atexit.register(cleanup)
    _reap_stale_demos()

    from rubban import paths
    from rubban.config import models as cfg
    from rubban.launch import lock, tmux
    from rubban.service import auth
    from rubban.service.runner import run_foreground
    from rubban.store import db, repo

    locs = paths.prepare(paths.resolve())
    service = f"[listen]\nport = {args.port}\n"
    service += f"[terminal]\nenabled = {str(args.terminal).lower()}\n"
    service += f"[composer]\nenabled = {str(args.composer).lower()}\n"
    paths.write_private_file(locs.service_config, service.encode())
    names = ["app", "site", "infra", "studio", "docs", "billing"]
    root = base / "ws"
    for n in names:
        (root / n).mkdir(parents=True, exist_ok=True)
    ws = cfg.Workspace.model_validate(
        {
            "name": "harbour",
            "root": str(root),
            "members": [{"name": n, "path": str(root / n), "role": f"{n} repo"} for n in names],
        }
    )
    cfg.save_workspace(locs, ws)
    lock.acquire(locs, "harbour")
    conn = db.connect(locs.database)
    now = dt.datetime.now(dt.UTC)

    def ts(sec: int) -> str:
        return (now - dt.timedelta(seconds=sec)).isoformat(timespec="milliseconds")

    plans: dict[str, list[tuple[str, int, str | None, str | None]]] = {
        "app": [("session_started", 600, None, None), ("prompt_submitted", 95, "p1", None),
                ("tool_started", 40, "p1", None)],
        "site": [("session_started", 900, None, None), ("prompt_submitted", 300, "p2", None),
                 ("permission_requested", 120, "p2", None)],
        "infra": [("session_started", 900, None, None),
                  ("prompt_submitted", 400, "p3", "message:uds:/tmp/x.sock"),
                  ("turn_ended", 65, "p3", None)],
        "studio": [("session_started", 1200, None, None)],
        "docs": [],
        "billing": [("session_started", 1800, None, None), ("prompt_submitted", 700, "p4", None),
                    ("turn_failed", 500, "p4", None)],
    }  # fmt: skip
    for n in names:
        s = tmux.session_name("harbour", n)
        tmux.create_session(
            name=s, workspace="harbour", member=n, cwd=root / n, window="claude",
            argv=["sh", "-c", f"printf 'demo session {n}\\n'; {SILENT_READER}"],
        )  # fmt: skip
        lid = repo.record_launch(
            conn, workspace="harbour", member=n, kind="member_session", tmux_session=s,
            tmux_window="claude", argv=["claude", f"--name={n}"], settings_path=None,
            cwd=str(root / n),
        )  # fmt: skip
        conn.execute("UPDATE launch_record SET started_at = ? WHERE id = ?", (ts(2000), lid))
        repo.bind_claude_session(conn, lid, f"demo-{n}")
        for kind, sec, pid, origin in plans[n]:
            detail: dict[str, object] = {"error": "rate_limit"} if kind == "turn_failed" else {}
            repo.add_observation(
                conn, launch_id=lid, source="hook:demo", kind=kind, received_at=ts(sec),
                prompt_id=pid, origin=origin, detail=detail,
            )  # fmt: skip
    # The lead: the board's room (FR-083). Idle, so the room's message box is usable.
    lead = tmux.session_name("harbour", "lead")
    (base / "lead").mkdir()
    tmux.create_session(
        name=lead, workspace="harbour", member="lead", cwd=base / "lead", window="claude",
        argv=["sh", "-c", "exec " + shlex.join([
            sys.executable, str(Path(__file__).with_name("demo_lead.py")), "harbour",
            str(locs.ingest_socket), str(locs.spool / "harbour.jsonl"),
        ])],
    )  # fmt: skip
    lead_id = repo.record_launch(
        conn, workspace="harbour", member=None, kind="lead_session", tmux_session=lead,
        tmux_window="claude", argv=["claude", "--name=lead"], settings_path=None,
        cwd=str(base / "lead"),
    )  # fmt: skip
    repo.bind_claude_session(conn, lead_id, "demo-lead")
    repo.add_observation(
        conn, launch_id=lead_id, source="hook:demo", kind="session_started", received_at=ts(300)
    )
    auth.create_user(conn, "owner", DEMO_PASSWORD)
    auth.create_user(conn, "brother", DEMO_PASSWORD)
    conn.close()
    info = os.environ.get("RUBBAN_E2E_INFO")
    if info:
        Path(info).write_text(
            json.dumps({"socket": str(locs.ingest_socket), "spool": str(locs.spool)}), "utf-8"
        )
    run_foreground(locs, "harbour")


if __name__ == "__main__":
    main()
