"""Run a real Rubban service over a seeded demo harbour, for board end-to-end tests.

    python tests/fixtures/board_demo.py --port 8432

Everything lives in a throwaway temp folder and a private tmux server; nothing touches the
user's real Rubban config, sessions or tmux. Users: ``owner`` and ``brother``, both with the
password in ``DEMO_PASSWORD``. Each session is a stand-in agent (``demo_agent.py``) that answers
board messages with a canned reply through the real hook path. When ``RUBBAN_E2E_INFO`` names a
file, the hook socket and spool paths are written there, so end-to-end tests can drive live state
through the real ``rub-hook`` forwarder. Each session ``<name>`` is bound to Claude session
``demo-<name>``.

The seeded states (005 adds Stopped, Stale, the models and the third permission; 006 adds the
saved prompts, an attached image and a session lock; 007 adds the workbench tools, studio's
file versions and its memory files):

harbour (the lead and six members)
    lead     Idle (no turn yet), so the room's message box is usable.
    app      Working (a tool started 40 s ago), started with ``--model=opus``.
    site     Waiting on me: a Bash permission 2 min old, started with ``--model=sonnet``.
    infra    Stale: its last signal is a tool start 3 h old (past the 2 h tool limit). Its
             conversation is locked by the owner (006), so nothing can be typed into it.
    studio   Ready to review: a turn it ended about a minute ago. Its thread holds a message
             from the owner with a small generated PNG attached (006), kept under the demo's
             state folder like any upload, and it can be restarted (a stand-in transcript).
             007: two replies name ``out/promo.png``: v2 of 2 is on disk (written before the
             stand-in starts, which never rewrites it), v1 of 2 is missing. Its ``CLAUDE.md``
             and auto-memory (``brand.md``, a 45-day-old ``old-notes.md``, a ``linked.md``
             symlink pointing outside); the config folder's credentials and settings stay out.
    docs     Stopped by ``rub down`` (``ended_by='cli'``) 15 min ago: no card, no process.
    billing  Failed with ``rate_limit`` (Rate-limited). Its running conversation is a plan
             conversation of the lead's "Checkout redesign plan", in plan mode 45 s ago.
    prompts  Saved prompts (006): "Run the tests" and "Summarise what changed" for the
             project, "Open a PR" for studio.
    tools    007: every workbench tool on (files, notes, PRs & CI, memory, partner).
tickets (011; on the board, "conversations" with references, prefix HA)
    HA-3     Newest. Started on the lead (its running conversation, titled from its first
             message); site joined by a mention (its running conversation, thread HA-3-site).
    HA-2     Started on app (its running conversation carries the bare HA-2).
    HA-4     Started on infra (its running, locked conversation).
    HA-1     "Release plan for version 2", titled by the user, started on the lead: its thread
             is the lead's stopped past conversation. docs was added and never started; infra
             was added and has no thread here while it runs in HA-4 (busy elsewhere).
    Every other member and past conversation is in no ticket.
atlas (no lead; workbench tools at the default, all off)
    mobile   Waiting on me: a Bash permission 3 min old.
    backend  Waiting on me: a Bash permission 10 min old (the third one, oldest first).
    012      legacy: an archived agent. scrapped: a removed agent whose one conversation is kept,
             labelled removed. The lead has a chosen folder (atlas's own root), which holds both
             agents' folders: a confirmed overlap. Folder observations for both agents and the lead.
"""

from __future__ import annotations

import argparse
import atexit
import datetime as dt
import json
import os
import re
import shlex
import shutil
import signal
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # the real import waits until main() has set the demo's environment
    from rubban import paths

DEMO_PASSWORD = "demo-password-123"  # test-only credential for a throwaway local service
DEMO_COMMAND = 'echo "demo command" > demo.txt'  # what the stand-in dialog asks (demo_agent.py)


def demo_png(width: int = 64, height: int = 40) -> bytes:
    """A small PNG made here, so the demo carries no binary file: two bands of colour. The same
    bytes every run (zlib is deterministic for the same input and level)."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(
        b"\x00" + bytes((30, 110, 200) if y < height // 2 else (240, 180, 40)) * width
        for y in range(height)
    )
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)  # 8-bit RGB
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )  # fmt: skip


RUNTIME_PARENT = Path("/tmp")  # short: the hook socket's path must fit a Unix socket address
_BASE = re.compile(r"rubban-e2e-(\d+)-[^-]+")  # this demo's base folder, named by its PID


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # someone else's process: alive
    return True


def _reap_stale_demos(tmp: Path | None = None, runtime_parent: Path = RUNTIME_PARENT) -> None:
    """A demo killed outright (SIGKILL) never runs its cleanup: stop the tmux servers of dead
    demos and remove their folders, the base folder (``rubban-e2e-<pid>-…`` in the temp folder)
    and its runtime folder (``/tmp/rube2e-<pid>``), as board/scripts/e2e-empty.mjs does. Only
    folders named by a PID that is gone; a folder of the older naming (no PID) is never touched."""
    socks = Path(os.environ.get("TMUX_TMPDIR", "/tmp")) / f"tmux-{os.getuid()}"
    for sock in socks.glob("rubban-e2e-*"):
        # The demo's own server, its 007 partner-shell server and its 009 console server.
        pid = (
            sock.name.removeprefix("rubban-e2e-").removesuffix("-partner").removesuffix("-console")
        )
        if pid.isdigit() and not _alive(int(pid)):
            subprocess.run(
                ["tmux", "-L", sock.name, "kill-server"], capture_output=True, check=False
            )
            sock.unlink(missing_ok=True)
    for base in (tmp or Path(tempfile.gettempdir())).glob("rubban-e2e-*"):
        found = _BASE.fullmatch(base.name)
        if found is None or _alive(int(found[1])) or not base.is_dir() or base.is_symlink():
            continue
        shutil.rmtree(base, ignore_errors=True)
        shutil.rmtree(runtime_parent / f"rube2e-{found[1]}", ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8432)
    ap.add_argument("--host", help='listen address(es): "private" = loopback + LAN/VPN addresses')
    ap.add_argument("--terminal", action="store_true", help="enable the web terminal (needs ttyd)")
    ap.add_argument("--composer", action="store_true", help="enable typing into sessions")
    ap.add_argument("--answer", action="store_true", help="allow answering permission requests")
    ap.add_argument(
        "--console", action="store_true", help="enable the rub console (needs --terminal)"
    )
    args = ap.parse_args()

    # Playwright ends a run with SIGTERM (gracefulShutdown): until the service takes SIGTERM over
    # (run_foreground stops cleanly on it), it still exits through atexit, so the folders go even
    # when the run ends while the demo is seeding.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    pid = os.getpid()
    base = Path(tempfile.mkdtemp(prefix=f"rubban-e2e-{pid}-"))
    sock = f"rubban-e2e-{pid}"
    os.environ.update(
        RUBBAN_CONFIG_DIR=str(base / "cfg"),
        RUBBAN_STATE_DIR=str(base / "state"),
        RUBBAN_RUNTIME_DIR=str(RUNTIME_PARENT / f"rube2e-{pid}"),
        RUBBAN_TMUX_SOCKET=sock,
        RUBBAN_TMUX_CONF=os.devnull,  # a private server that never runs the user's tmux.conf
    )
    # 002: the board can start conversations, which runs `claude` from PATH. The demo must never
    # start the real one: a stand-in (fake_claude.py) answers every message with a canned reply.
    stand_in = base / "bin"
    stand_in.mkdir(parents=True)
    exe = stand_in / "claude"
    exe.write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} "
        f'{shlex.quote(str(Path(__file__).with_name("fake_claude.py")))} "$@"\n'
    )
    exe.chmod(0o755)
    os.environ.update(
        PATH=f"{stand_in}{os.pathsep}{os.environ['PATH']}",
        CLAUDE_CONFIG_DIR=str(base / "claude-config"),  # never the user's own ~/.claude
        FAKE_CLAUDE_REPLY="1", FAKE_CLAUDE_SCRIPT="start", FAKE_CLAUDE_VERSION="2.1.306",
    )  # fmt: skip

    def cleanup() -> None:
        # 007 partner shells and 009 consoles have servers of their own.
        for server in (sock, f"{sock}-partner", f"{sock}-console"):
            subprocess.run(["tmux", "-L", server, "kill-server"], capture_output=True, check=False)
        shutil.rmtree(base, ignore_errors=True)
        shutil.rmtree(os.environ["RUBBAN_RUNTIME_DIR"], ignore_errors=True)

    atexit.register(cleanup)
    _reap_stale_demos()

    from rubban import paths
    from rubban.config import models as cfg
    from rubban.launch import lock, settings, tmux
    from rubban.service import auth
    from rubban.service.runner import run_foreground
    from rubban.store import db, repo

    locs = paths.prepare(paths.resolve())
    service = f"[listen]\nport = {args.port}\n"
    if args.host:
        hosts = args.host.split(",")
        service += f"host = {json.dumps(hosts[0] if len(hosts) == 1 else hosts)}\n"
    service += f"[terminal]\nenabled = {str(args.terminal).lower()}\n"
    service += f"[console]\nenabled = {str(args.console).lower()}\n"
    service += f"[composer]\nenabled = {str(args.composer).lower()}\n"
    service += f"answer_permissions = {str(args.answer).lower()}\n"
    paths.write_private_file(locs.service_config, service.encode())
    names = ["app", "site", "infra", "studio", "docs", "billing"]
    root = base / "ws"
    for n in names:
        (root / n).mkdir(parents=True, exist_ok=True)
    # 007: studio's out/promo.png, written before its stand-in starts (which then leaves it
    # alone), with the bytes the stand-in makes, 90 s old: version 2 of 2 on the board.
    from demo_agent import png as agent_png

    promo = root / "studio" / "out" / "promo.png"
    promo.parent.mkdir(parents=True, exist_ok=True)
    promo.write_bytes(agent_png())
    t2 = time.time_ns() - 90 * 10**9
    os.utime(promo, ns=(t2, t2))
    ws = cfg.Workspace.model_validate(
        {
            "name": "harbour",
            "root": str(root),
            # Remote Control on for the project (D-27), and off by docs' own choice, so the demo
            # shows both a session the Claude app can open and one it cannot.
            "remote_control": True,
            "members": [
                {"name": n, "path": str(root / n), "role": f"{n} repo"}
                | ({"remote_control": False} if n == "docs" else {})
                for n in names
            ],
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
        # Stale (005): a tool started 3 h ago and nothing since, past state.STALE_TOOL.
        "infra": [("session_started", 4 * 3_600, None, None),
                  ("prompt_submitted", 3 * 3_600 + 60, "p3", "message:uds:/tmp/x.sock"),
                  ("tool_started", 3 * 3_600, "p3", None)],
        "studio": [("session_started", 1200, None, None), ("prompt_submitted", 240, "p5", None),
                   ("turn_ended", 65, "p5", None)],
        "docs": [],
        "billing": [("session_started", 1800, None, None), ("prompt_submitted", 700, "p4", None),
                    ("turn_failed", 500, "p4", None)],
    }  # fmt: skip
    tokens: dict[str, str] = {}

    def agent_argv(member: str, *extra: str) -> list[str]:
        """A stand-in session that answers through the real rub-hook path (demo_agent.py)."""
        tokens[member] = settings.new_token()  # like a real launch: its events need its secret
        return ["sh", "-c", "exec " + shlex.join([
            sys.executable, str(Path(__file__).with_name("demo_agent.py")), "harbour", member,
            str(locs.ingest_socket), str(locs.spool / "harbour.jsonl"), tokens[member], *extra,
        ])]  # fmt: skip

    models = {"app": "opus", "site": "sonnet"}  # as `--model=` on their command lines (005)
    launch_ids: dict[str, str] = {}
    for n in names:
        s = tmux.session_name("harbour", n)
        if n != "docs":  # docs was stopped by `rub down`: its process is gone (below)
            tmux.create_session(
                name=s, workspace="harbour", member=n, cwd=root / n, window="claude",
                argv=agent_argv(n, "dialog:Bash") if n == "site" else agent_argv(n),
            )  # fmt: skip
        else:
            tokens[n] = settings.new_token()
        lid = repo.record_launch(
            conn, workspace="harbour", member=n, kind="member_session", tmux_session=s,
            tmux_window="claude", settings_path=None,
            argv=["claude", f"--name={n}", *([] if n == "docs" else [f"--remote-control={n}"]),
                  *([f"--model={models[n]}"] if n in models else [])],
            cwd=str(root / n), hook_token_hash=settings.token_hash(tokens[n]),
        )  # fmt: skip
        launch_ids[n] = lid
        started = 4 * 3_600 + 60 if n == "infra" else 2000
        conn.execute("UPDATE launch_record SET started_at = ? WHERE id = ?", (ts(started), lid))
        repo.bind_claude_session(conn, lid, f"demo-{n}")
        for kind, sec, pid, origin in plans[n]:
            command = DEMO_COMMAND if kind == "permission_requested" else None
            detail: dict[str, object] = (
                {"error": "rate_limit"} if kind == "turn_failed"
                else {"tool_name": "Bash"} if kind == "permission_requested" else {}
            )  # fmt: skip
            oid = repo.add_observation(
                conn, launch_id=lid, source="hook:demo", kind=kind, received_at=ts(sec),
                prompt_id=pid, origin=origin, detail=detail,
            )  # fmt: skip
            if command and oid:  # what ingest keeps from the PermissionRequest hook
                repo.remember_command(conn, lid, oid, command)
    # The lead: the board's room (FR-083). Idle, so the room's message box is usable.
    lead = tmux.session_name("harbour", "lead")
    (base / "lead").mkdir()
    tmux.create_session(
        name=lead, workspace="harbour", member="lead", cwd=base / "lead", window="claude",
        argv=agent_argv("lead"),
    )  # fmt: skip
    lead_token = tokens["lead"]
    lead_id = repo.record_launch(
        conn, workspace="harbour", member=None, kind="lead_session", tmux_session=lead,
        tmux_window="claude", argv=["claude", "--name=lead", "--remote-control=lead"],
        settings_path=None,
        cwd=str(base / "lead"), hook_token_hash=settings.token_hash(lead_token),
    )  # fmt: skip
    repo.bind_claude_session(conn, lead_id, "demo-lead")
    repo.add_observation(
        conn, launch_id=lead_id, source="hook:demo", kind="session_started", received_at=ts(300)
    )
    # 011: three tickets (the module docstring). Numbered in the order made: HA-1 is the oldest.
    day = 86_400
    release = repo.create_ticket(conn, workspace="harbour", prefix=ws.ticket_prefix,
                                 started_agent="", source="cli", at=ts(6 * day + 600))  # fmt: skip
    on_app = repo.create_ticket(conn, workspace="harbour", prefix=ws.ticket_prefix,
                                started_agent="app", source="cli", at=ts(2000))  # fmt: skip
    pricing = repo.create_ticket(conn, workspace="harbour", prefix=ws.ticket_prefix,
                                 started_agent="", source="cli", at=ts(2000))  # fmt: skip
    on_infra = repo.create_ticket(conn, workspace="harbour", prefix=ws.ticket_prefix,
                                  started_agent="infra", source="cli", at=ts(14_400))  # fmt: skip
    in_ticket = {"lead": (pricing.id, ""), "site": (pricing.id, "site"), "app": (on_app.id, ""),
                 "infra": (on_infra.id, "")}  # fmt: skip
    repo.add_to_roster(conn, pricing.id, "site", added_by="user", added_how="mention",
                       source="board")  # fmt: skip
    # 002: each running session is the current conversation of its member (or the lead).
    for n, lid in [*launch_ids.items(), ("lead", lead_id)]:
        member = None if n == "lead" else n
        ticket_id, thread_ref = in_ticket.get(n, (None, ""))
        cid = repo.create_conversation(
            conn, workspace="harbour", member=member, folder=str(base / "lead" if member is None
            else root / n), claude_session_id=f"demo-{n}", bound_source="hook", at=ts(2000),
            ticket_id=ticket_id, thread_ref=thread_ref,
        )  # fmt: skip
        repo.link_launch(conn, lid, cid, f"demo-{n}", at=ts(2000))
        # As `rub up` records it, so the board can say where "running" came from (Constitution V).
        repo.add_lifecycle_event(conn, cid, "started", "cli", at=ts(2000))
        repo.claim_folder(conn, folder=str(base / "lead" if member is None else root / n),
                          conversation_id=cid, launch_id=lid)  # fmt: skip
    owner = auth.create_user(conn, "owner", DEMO_PASSWORD)
    auth.create_user(conn, "brother", DEMO_PASSWORD)
    # 002: past conversations on earlier days, so history shows its date groups (invented text).
    past: list[tuple[str | None, str, int, list[tuple[str, str]]]] = [
        ("app", "Rate limiting for the public API", day + 3_600, [
            ("user", "Add rate limiting to the public API, 60 requests a minute."),
            ("agent", "(Demo app) Added a token bucket per client key; tests cover the limit.")]),
        ("app", "Fix the flaky login test", 3 * day, [
            ("user", "The login test fails one run in ten. Find out why."),
            ("agent", "(Demo app) A clock race in the session fixture; fixed and repeated 200 "
                      "times without a failure.")]),
        ("app", "Upgrade the database driver", 40 * day, [
            ("user", "Upgrade the database driver to the latest release."),
            ("agent", "(Demo app) Upgraded; one deprecated call replaced.")]),
        ("site", "Pricing page copy in Arabic", 2 * day, [
            ("user", "راجع نص صفحة الأسعار باللغة العربية."),
            ("agent", "(Demo site) The Arabic pricing copy is updated; two headings were "
                      "shortened to fit on phones.")]),
        ("infra", "Staging certificate renewal", 75 * day, [
            ("user", "Renew the staging certificate before it expires."),
            ("agent", "(Demo infra) Renewed; it now expires in 90 days.")]),
        (None, "Release plan for version 2", 6 * day, [
            ("user", "Plan the release of version 2 across app, site and infra."),
            ("lead", "(Demo lead) app ships first behind a flag, site follows the same day, "
                     "infra changes nothing.")]),
    ]  # fmt: skip
    past.append(("retired", "Old export tool", 20 * day, [  # a member no longer configured
        ("user", "Retire the old CSV export tool."),
        ("agent", "(Demo retired) Removed; the new export covers every report.")]))  # fmt: skip
    past += [  # enough conversations to need "Show older" (pages of 50)
        ("docs", f"Docs fix {i + 1}", 9 * day + i * 3_600, [("user", f"Fix typo number {i + 1}.")])
        for i in range(55)
    ]
    # A conversation Rubban never bound to a Claude session (shows the never_bound reason).
    unbound = repo.create_conversation(
        conn, workspace="harbour", member="site", state="stopped", title="Header colours",
        title_source="user", folder=str(root / "site"), at=ts(4 * day),
    )  # fmt: skip
    repo.add_conversation_message(
        conn, conversation_id=unbound, author="user", text="Try darker header colours.",
        user_id=owner.id, created_at=ts(4 * day), max_age_days=None, max_messages=None,
    )  # fmt: skip
    for member, title, ago, messages in past:
        released = title == "Release plan for version 2"  # 011: HA-1's stopped lead thread
        cid = repo.create_conversation(
            conn, workspace="harbour", member=member, state="stopped", title=title,
            title_source="user", folder=str(base / "lead" if member is None else root / member),
            claude_session_id=f"demo-past-{member or 'lead'}-{ago}", bound_source="hook",
            at=ts(ago + 600), ticket_id=release.id if released else None,
        )  # fmt: skip
        if released:
            repo.set_ticket_title(conn, release.id, title, "user", user_id=owner.id)
            for added in ("docs", "infra"):  # joined in this order (or at one moment: by name)
                repo.add_to_roster(conn, release.id, added, added_by="user", added_how="choice",
                                   source="board", user_id=owner.id)  # fmt: skip
        repo.add_lifecycle_event(conn, cid, "started", "cli", at=ts(ago + 600))
        repo.add_lifecycle_event(conn, cid, "stopped", "cli", at=ts(ago - 1_800))
        for i, (author, text) in enumerate(messages):
            repo.add_conversation_message(
                conn, conversation_id=cid, author=author, text=text,
                user_id=owner.id if author == "user" else None, created_at=ts(ago - i * 300),
                max_age_days=None, max_messages=None,
            )  # fmt: skip
        if title == "Rate limiting for the public API":  # resumable: Claude Code still has it
            from rubban.launch import resumable

            kept = resumable.transcript_path(root / "app", f"demo-past-app-{ago}")
            kept.parent.mkdir(parents=True, exist_ok=True)
            kept.write_text('{"type": "stand-in"}\n')
        if title == "Staging certificate renewal":  # shortened by retention (FR-006 notice)
            conn.execute("UPDATE conversation SET pruned_at = ? WHERE id = ?", (ts(day), cid))
    # A little history, so threads are not empty on first look (invented demo text).
    history: list[tuple[str, str, str, int, str | None, tuple[str, ...]]] = [
        ("room", "user", "Where are we with the pricing page?", 1500, None, ("app", "site")),
        ("room", "lead", "(Demo lead) app has the /prices endpoint in progress; site is waiting "
         "for your approval to run a command.", 1440, None, ()),
        ("app", "user", "Add a GET /prices endpoint with tests.", 100, None, ()),
        ("infra", "user", "Draft the deploy plan for the staging cluster.", 3 * 3_600 + 60, None,
         ()),
        ("studio", "agent", "(Demo studio) The new icon set is ready to review: 24 icons, each "
         "in light and dark.", 65, "message:lead", ()),
        ("billing", "user", "Re-run the invoice export.", 700, None, ()),
    ]  # fmt: skip
    for thread, author, text, sec, origin, mentions in history:
        repo.add_room_message(
            conn, workspace="harbour", thread=thread,
            launch_id=lead_id if thread == "room" else launch_ids[thread], author=author,
            user_id=owner.id if author == "user" else None, text=text, origin=origin,
            mentions=mentions, created_at=ts(sec),
        )  # fmt: skip
        if author == "user":  # titled by the first thing the user sent (FR-032)
            lid = lead_id if thread == "room" else launch_ids[thread]
            repo.title_from_first_message(
                conn, repo.thread_conversation(conn, "harbour", thread, lid), text
            )
    # 002 US3: a second project running at the same time, under the same service (D-26).
    # "mobile" waits on you (a permission dialog), so Home's combined "Needs you" spans projects.
    atlas_root = base / "atlas"
    atlas_members = ["mobile", "backend"]
    for n in atlas_members:
        (atlas_root / n).mkdir(parents=True, exist_ok=True)
    cfg.save_workspace(locs, cfg.Workspace.model_validate({
        "name": "atlas", "root": str(atlas_root),
        "lead": {"enabled": False},
        "members": [{"name": n, "path": str(atlas_root / n), "role": f"{n} repo"}
                    for n in atlas_members],
    }))  # fmt: skip
    lock.acquire(locs, "atlas")
    for n in atlas_members:
        token = settings.new_token()
        s_name = tmux.session_name("atlas", n)
        extra = ["dialog:Bash"]  # both wait on a Bash permission (005: the third one)
        tmux.create_session(
            name=s_name, workspace="atlas", member=n, cwd=atlas_root / n, window="claude",
            argv=["sh", "-c", "exec " + shlex.join([
                sys.executable, str(Path(__file__).with_name("demo_agent.py")), "atlas", n,
                str(locs.ingest_socket), str(locs.spool / "atlas.jsonl"), token, *extra,
            ])],
        )  # fmt: skip
        lid = repo.record_launch(
            conn, workspace="atlas", member=n, kind="member_session", tmux_session=s_name,
            tmux_window="claude", settings_path=None,
            argv=["claude", f"--name={n}", *([] if n == "docs" else [f"--remote-control={n}"])],
            cwd=str(atlas_root / n), hook_token_hash=settings.token_hash(token),
        )  # fmt: skip
        tokens[f"atlas/{n}"] = token
        repo.bind_claude_session(conn, lid, f"demo-atlas-{n}")
        cid = repo.create_conversation(
            conn, workspace="atlas", member=n, folder=str(atlas_root / n),
            claude_session_id=f"demo-atlas-{n}", bound_source="hook", at=ts(1500),
        )  # fmt: skip
        repo.link_launch(conn, lid, cid, f"demo-atlas-{n}", at=ts(1500))
        repo.add_lifecycle_event(conn, cid, "started", "cli", at=ts(1500))
        repo.claim_folder(conn, folder=str(atlas_root / n), conversation_id=cid, launch_id=lid)
        repo.add_observation(conn, launch_id=lid, source="hook:demo", kind="session_started",
                             received_at=ts(1500))  # fmt: skip
        asked, waited = (400, 200) if n == "mobile" else (900, 600)
        repo.add_observation(
            conn, launch_id=lid, source="hook:demo", kind="prompt_submitted",
            received_at=ts(asked), prompt_id=f"a-{n}",
        )  # fmt: skip
        oid = repo.add_observation(
            conn, launch_id=lid, source="hook:demo", kind="permission_requested",
            received_at=ts(waited), prompt_id=f"a-{n}", detail={"tool_name": "Bash"},
        )  # fmt: skip
        if oid:
            repo.remember_command(conn, lid, oid, DEMO_COMMAND)
    # --- 002 US5 (board T078): plan first, then build. Invented demo text. ---------------------
    # The lead's stopped plan conversation has a plan reply and a captured plan document; app's
    # stopped plan conversation, linked to it, has its plan in its reply only (members have no plan
    # documents). billing's running conversation is a plan conversation of it too, whose session
    # reported plan mode 45 s ago (the mode badge; "Start implementation" stops it first). Moved
    # from docs in 005, which is now Stopped; billing keeps its rate_limit failed turn.
    import hashlib

    repo.set_permission_mode(conn, launch_ids["billing"], "plan", ts(45))
    lead_plan = repo.create_conversation(
        conn, workspace="harbour", member=None, state="stopped", start_mode="plan",
        title="Checkout redesign plan", title_source="user", folder=str(base / "lead"),
        claude_session_id="demo-plan-lead", bound_source="hook", at=ts(3_000),
    )  # fmt: skip
    conn.execute(
        "UPDATE conversation SET start_mode = 'plan', origin = 'plan_member', origin_id = ?"
        " WHERE workspace = 'harbour' AND member = 'billing' AND state = 'running'",
        (lead_plan,),
    )
    # --- 005: docs Stopped by `rub down`, as stop_sessions records it: the launch ended with
    # ended_by='cli', its conversation stopped with a "cli" lifecycle event, 15 minutes ago.
    docs_conv = repo.current_session(conn, launch_ids["docs"])
    repo.end_launch(conn, launch_ids["docs"], ended_by="cli")
    conn.execute(
        "UPDATE launch_record SET ended_at = ? WHERE id = ?", (ts(900), launch_ids["docs"])
    )
    if docs_conv is not None and repo.mark_stopped(conn, docs_conv[0]):
        repo.add_lifecycle_event(conn, docs_conv[0], "stopped", "cli", at=ts(900))
    app_plan = repo.create_conversation(
        conn, workspace="harbour", member="app", state="stopped", start_mode="plan",
        origin="plan_member", origin_id=lead_plan, title="Checkout redesign: app",
        title_source="user", folder=str(root / "app"), claude_session_id="demo-plan-app",
        bound_source="hook", at=ts(2_900),
    )  # fmt: skip
    for cid, author, text, sec in [
        (lead_plan, "user", "Plan the checkout redesign across app and docs.", 2_950),
        (lead_plan, "lead", "(Demo lead) Plan: app adds the new checkout endpoint behind a flag; "
                            "docs describes it once it ships.", 2_500),
        (app_plan, "user", "Investigate what the checkout endpoint needs in app.", 2_850),
        (app_plan, "agent", "(Demo app) Plan: one new route, one migration, tests for both.",
         2_600),
    ]:  # fmt: skip
        repo.add_conversation_message(
            conn, conversation_id=cid, author=author, text=text,
            user_id=owner.id if author == "user" else None, created_at=ts(sec),
            max_age_days=None, max_messages=None,
        )  # fmt: skip
    for cid, sec in [(lead_plan, 3_000), (app_plan, 2_900)]:
        repo.add_lifecycle_event(conn, cid, "started", "board", at=ts(sec))
        repo.add_lifecycle_event(conn, cid, "stopped", "board", at=ts(2_400))
    plan_doc = (
        b"# Checkout redesign\n\n1. app: add POST /checkout behind the `new_checkout` flag.\n"
        b"2. docs: describe the new checkout once it ships.\n"
    )  # fmt: skip
    sha = hashlib.sha256(plan_doc).hexdigest()
    paths.write_private_file(locs.plan_versions / lead_plan / f"{sha}.md", plan_doc)
    repo.add_plan_version(
        conn, lead_plan, sha256=sha, name="checkout-redesign.md", size=len(plan_doc),
        truncated=False, captured_at=ts(2_500),
    )  # fmt: skip
    # --- 002 US6 (board T084): the project brief. Invented demo text. ---------------------------
    # harbour's brief is at revision 2; infra's stopped "Brief walkthrough" started with revision 1,
    # so it shows "started with an older brief".
    from rubban.config import brief as project_brief

    project_brief.save_instructions(
        locs, conn, "harbour", "Harbour sells ferry tickets. Say 'crossing', never 'trip'.\n",
        base_revision=None, user_id=owner.id,
    )  # fmt: skip
    walkthrough = repo.create_conversation(
        conn, workspace="harbour", member="infra", state="stopped", title="Brief walkthrough",
        title_source="user", folder=str(root / "infra"), claude_session_id="demo-brief-infra",
        bound_source="hook", brief_revision_started=1, at=ts(5_000),
    )  # fmt: skip
    repo.add_conversation_message(
        conn, conversation_id=walkthrough, author="user", text="Read the brief and sum it up.",
        user_id=owner.id, created_at=ts(5_000), max_age_days=None, max_messages=None,
    )  # fmt: skip
    repo.add_lifecycle_event(conn, walkthrough, "started", "cli", at=ts(5_000))
    repo.add_lifecycle_event(conn, walkthrough, "stopped", "cli", at=ts(4_200))
    project_brief.save_instructions(
        locs, conn, "harbour",
        "Harbour sells ferry tickets. Say 'crossing', never 'trip'. Prices include port fees.\n",
        base_revision=1, user_id=owner.id,
    )  # fmt: skip
    # --- 002 US7 (board T087): spaces. One space, "Client work", holds atlas; harbour is in no
    # space, so Home and the switcher show both a space and "No space". No conversations seeded.
    from rubban.config import spaces as project_spaces

    project_spaces.add(locs, "client-work", "Client work")
    project_spaces.set_projects(locs, "client-work", ["atlas"])
    # --- 002 US8 (board T090): separate copies. studio's copies are allowed (its opt-in on);
    # infra's stopped "Certificate check" ran in its own copy "cert-check", so its row is labelled
    # and its record says the copy is the user's. Invented demo text.
    harbour = cfg.load_workspace(locs.workspaces / "harbour.toml")
    # A tuple, as the model declares it: model_copy does not validate, and a list would make
    # Pydantic warn when the workspace is saved.
    cfg.save_workspace(locs, harbour.model_copy(update={"members": tuple(
        m.model_copy(update={"worktrees": True}) if m.name == "studio" else m
        for m in harbour.members
    )}))  # fmt: skip
    in_copy = repo.create_conversation(
        conn, workspace="harbour", member="infra", state="stopped", title="Certificate check",
        title_source="user", folder=str(root / "infra"),
        worktree="cert-check", claude_session_id="demo-copy-infra", bound_source="hook",
        at=ts(7_000),
    )  # fmt: skip
    repo.add_conversation_message(
        conn, conversation_id=in_copy, author="user", text="Check the certificate dates.",
        user_id=owner.id, created_at=ts(7_000), max_age_days=None, max_messages=None,
    )  # fmt: skip
    repo.add_lifecycle_event(conn, in_copy, "started", "board", at=ts(7_000))
    repo.add_lifecycle_event(conn, in_copy, "stopped", "board", at=ts(6_400))
    # --- 006: saved prompts, an attached image and a session lock. Invented demo text. --------
    # The stand-in reports 2.1.306 (above), the version Attach and Compact were measured on.
    for scope, member, label, text in [
        ("project", None, "Run the tests", "Run the tests and tell me what fails."),
        ("project", None, "Summarise what changed", "Summarise what changed since my last "
                                                    "message, in five lines or fewer."),
        ("member", "studio", "Open a PR", "Open a pull request for this work."),
    ]:  # fmt: skip
        repo.add_prompt(conn, workspace="harbour", scope=scope, member=member, label=label,
                        text=text, user_id=owner.id, at=ts(day))  # fmt: skip
    # studio: the owner's message that asked for its turn, with an image, stored as an upload
    # is (<state>/attachments/<conversation>/<id>.png, 0600) and sent with its message.
    studio_conv = repo.launch_conversation_of(conn, launch_ids["studio"])
    assert studio_conv is not None
    image, shot = demo_png(), db.new_id()
    paths.write_private_file(locs.attachments / studio_conv / f"{shot}.png", image)
    repo.add_attachment(
        conn, conversation_id=studio_conv, launch_id=launch_ids["studio"], uploaded_by=owner.id,
        media_type="image/png", size=len(image), name="icon-grid.png", attachment_id=shot,
        at=ts(250),
    )  # fmt: skip
    repo.reserve_attachments(conn, [shot], conversation_id=studio_conv, user_id=owner.id)
    asked = "Use this grid for the new icon set."
    with repo.transaction(conn):
        mid = repo.add_conversation_message(
            conn, conversation_id=studio_conv, author="user", text=asked, user_id=owner.id,
            launch_id=launch_ids["studio"], created_at=ts(245), max_age_days=None,
            max_messages=None,
        )  # fmt: skip
        repo.mark_sent(conn, [shot], message_id=mid)
    repo.title_from_first_message(conn, studio_conv, asked)
    # Claude Code still has studio's running conversation, so Restart can be pressed on it.
    from rubban.launch import resumable as studio_resumable

    kept = studio_resumable.transcript_path(root / "studio", "demo-studio")
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text('{"type": "stand-in"}\n')
    seed_workbench(conn, base, root, studio_conv, launch_ids["studio"], promo, t2, ts)
    # infra: locked by the owner 10 minutes ago.
    infra_conv = repo.launch_conversation_of(conn, launch_ids["infra"])
    assert infra_conv is not None
    repo.lock_conversation(conn, infra_conv, owner.id, at=ts(600))
    seed_usage(conn, launch_ids | {"lead": lead_id}, now, ts)
    harbour = cfg.load_workspace(locs.workspaces / "harbour.toml")
    # atlas: no cost, and its workbench tools stay at the default (all off).
    tools = cfg.Tools(files=True, notes=True, prs=True, memory=True, partner=True)  # 007
    cfg.save_workspace(locs, harbour.model_copy(update={
        "show_cost": True, "board": harbour.board.model_copy(update={"tools": tools}),
    }))  # fmt: skip
    # 011: the tickets' activity as the docstring orders them (adding agents touched them now).
    activity = [(pricing.id, 60), (on_app.id, 100), (on_infra.id, 10_800), (release.id, 6 * day)]
    for tid, sec in activity:
        conn.execute("UPDATE ticket SET last_activity_at = ? WHERE id = ?", (ts(sec), tid))
    seed_onboarding(conn, locs, atlas_root, ts)
    conn.close()
    info = os.environ.get("RUBBAN_E2E_INFO")
    if info:
        Path(info).write_text(
            json.dumps(
                {
                    "socket": str(locs.ingest_socket),
                    "spool": str(locs.spool),
                    "tmux": sock,
                    "tokens": tokens,
                }
            ),
            "utf-8",
        )
    run_foreground(locs, "harbour")


def seed_onboarding(
    conn: sqlite3.Connection, locs: paths.Locations, atlas_root: Path, ts: Callable[[int], str]
) -> None:  # fmt: skip
    """012: atlas gains an archived agent (``legacy``), a removed agent (``scrapped``, its one
    past conversation kept and labelled removed), a chosen lead folder (atlas's own root, which
    holds both agents' folders: an overlap the owner has confirmed) and folder observations, so
    the readiness lines have something to say. Every folder is a throwaway one under the demo's
    base folder; the lead is never started."""
    from rubban.config import models as cfg
    from rubban.discovery import overlaps
    from rubban.store import repo

    legacy = atlas_root / "legacy"
    legacy.mkdir(exist_ok=True)
    ws = cfg.with_ids(cfg.load_workspace(locs.workspaces / "atlas.toml"))
    archived = cfg.Member.model_validate({
        "name": "legacy", "path": str(legacy), "role": "legacy repo", "id": cfg.new_member_id(
            [m.id for m in ws.members]),
        "archived_at": dt.datetime.now(dt.UTC) - dt.timedelta(days=3),
    })  # fmt: skip
    ws = ws.model_copy(update={
        "members": (*ws.members, archived),
        "lead": ws.lead.model_copy(update={"enabled": False, "folder": atlas_root}),
    })  # fmt: skip
    found = overlaps.Folders([ws]).check("atlas")  # the lead's folder holds mobile and backend
    entries = {e for o in found for e in overlaps.confirmation_entries(o)}
    ws = ws.model_copy(update={"lead": ws.lead.model_copy(
        update={"overlap_confirmed": tuple(sorted(entries, key=lambda e: e.participant))}
    )})  # fmt: skip
    cfg.save_workspace(locs, ws)
    # A removed agent: no longer in the file, its record kept and labelled "removed".
    gone = repo.create_conversation(
        conn, workspace="atlas", member="scrapped", state="stopped", title="Old build scripts",
        title_source="user", folder=str(atlas_root / "scrapped"), at=ts(12 * 86_400),
    )  # fmt: skip
    repo.add_conversation_message(
        conn, conversation_id=gone, author="user", text="Tidy the old build scripts.",
        user_id=None, created_at=ts(12 * 86_400), max_age_days=None, max_messages=None,
    )  # fmt: skip
    repo.mark_removed_agent(conn, "atlas", "scrapped", cfg.new_member_id())
    # What was last observed in each folder (the readiness lines read the folders themselves).
    inherited = [{"path": str(atlas_root / "CLAUDE.md"), "decided": "excluded",
                  "excludable": True}]  # fmt: skip
    seen_by_agent = [
        ("mobile", ["git", "claude_md"], "yes"),
        ("backend", ["git"], "no"),
        ("", ["claude_md"], "unknown"),
    ]
    for agent, signals, seen in seen_by_agent:
        repo.put_folder_observation(
            conn, "atlas", agent, state="present", signals=signals,
            inherited=inherited if agent else [], seen_before=seen, observed_at=ts(600),
        )  # fmt: skip


def seed_workbench(
    conn: sqlite3.Connection, base: Path, root: Path, studio_conv: str, studio_launch: str,
    promo: Path, t2: int, ts: Callable[[int], str],
) -> None:  # fmt: skip
    """007: studio's two replies naming out/promo.png and the two versions they saw (v1 is on
    no disk, so it reads "missing"), and its memory and instruction files. Invented text."""
    from rubban.launch import resumable
    from rubban.store import repo

    replies = [
        (7200, "(Demo studio) First cut of the promo image: out/promo.png"),
        (90, "(Demo studio) Brighter background on out/promo.png, same size."),
    ]
    mids: list[str] = []
    for sec, text in replies:
        mids.append(repo.add_room_message(
            conn, workspace="harbour", thread="studio", launch_id=studio_launch, author="agent",
            text=text, created_at=ts(sec),
        ))  # fmt: skip
    st = promo.stat()
    repo.record_file_version(
        conn, studio_conv, "out/promo.png", t2 - 7200 * 10**9, st.st_size + 37,
        message_id=mids[0], at=ts(7200),
    )  # fmt: skip
    repo.record_file_version(
        conn, studio_conv, "out/promo.png", st.st_mtime_ns, st.st_size, message_id=mids[1],
        at=ts(90),
    )  # fmt: skip
    studio = root / "studio"
    (studio / "CLAUDE.md").write_text(
        '# studio\n\nUse the brand palette in docs/palette.md. Say "crossing", never "trip".\n'
    )
    config = base / "claude-config"
    memory = config / "projects" / resumable.encoded(studio) / "memory"
    memory.mkdir(parents=True, exist_ok=True)
    (memory / "brand.md").write_text("Primary colour is harbour blue.\n")
    old = memory / "old-notes.md"
    old.write_text("Early notes on the timetable layout, kept for reference.\n")
    aged = time.time() - 45 * 86_400
    os.utime(old, (aged, aged))
    elsewhere = base / "elsewhere.md"
    elsewhere.write_text("A note kept outside the memory folder.\n")
    (memory / "linked.md").symlink_to(elsewhere)
    # Neither may appear in the Memory list: only memory and instruction files are shown.
    (config / ".credentials.json").write_text('{"demo": "stand-in, not a credential"}\n')
    (config / "settings.json").write_text("{}\n")


def seed_usage(
    conn: sqlite3.Connection, launches: dict[str, str], now: dt.datetime, ts: Callable[[int], str]
) -> None:
    """008 (quickstart): status-line readings over 14 days for harbour's sessions, through the
    real store path (``record_usage``), so the daily amounts are what ingest would keep. studio
    ends on "Context 61% · 122k of 200k", "+412 / -96" and $14.86; app switches model on some days;
    billing's own reading has a full 5-hour window, so its Rate-limited card says when it resets;
    the newest reading (studio's) leaves the account's plan windows at 41% and 12%. atlas: mobile
    reports usage (its project shows no cost), backend's own status line is off. Invented
    numbers."""
    from rubban.store import repo

    for lid in launches.values():
        conn.execute("UPDATE launch_record SET statusline = 'installed' WHERE id = ?", (lid,))
    rows = conn.execute("SELECT id, member FROM launch_record WHERE workspace = 'atlas'").fetchall()
    atlas: dict[str, str] = {r["member"]: r["id"] for r in rows}
    conn.execute("UPDATE launch_record SET statusline = 'installed' WHERE id = ?",
                 (atlas["mobile"],))  # fmt: skip
    conn.execute("UPDATE launch_record SET statusline = 'owner_off' WHERE id = ?",
                 (atlas["backend"],))  # fmt: skip
    epoch = int(now.timestamp())
    final: dict[str, dict[str, object]] = {
        "studio": {"cost": 14.86, "lines_added": 412, "lines_removed": 96,
                   "context_tokens": 122_000, "context_pct": 61, "effort": "high"},
        "app": {"cost": 9.4, "lines_added": 640, "lines_removed": 210,
                "context_tokens": 88_000, "context_pct": 44, "effort": "xhigh"},
        "site": {"cost": 4.2, "lines_added": 150, "lines_removed": 40,
                 "context_tokens": 52_000, "context_pct": 26, "effort": "medium"},
        "infra": {"cost": 2.75, "lines_added": 60, "lines_removed": 12,
                  "context_tokens": 30_000, "context_pct": 15, "effort": "medium"},
        "docs": {"cost": 1.1, "lines_added": 90, "lines_removed": 30,
                 "context_tokens": 20_000, "context_pct": 10, "effort": "low"},
        "billing": {"cost": 6.3, "lines_added": 120, "lines_removed": 64,
                    "context_tokens": 140_000, "context_pct": 70, "effort": "high"},
        "lead": {"cost": 3.5, "lines_added": 0, "lines_removed": 0,
                 "context_tokens": 64_000, "context_pct": 32, "effort": "high"},
        "mobile": {"cost": 2.0, "lines_added": 75, "lines_removed": 20,
                   "context_tokens": 41_000, "context_pct": 21, "effort": "medium"},
    }  # fmt: skip
    # The newest reading of each, seconds ago: current for the running ones (the stand-ins send
    # hooks once they start, and a reading far behind them reads as stale, U8a); infra's is as
    # old as its last signal; docs' is from before it was stopped. billing's comes before
    # studio's, so studio's is the account's newest.
    last_at = {"studio": 2, "app": 3, "site": 3, "infra": 3 * 3_600 + 30, "docs": 960,
               "billing": 4, "lead": 3, "mobile": 3}  # fmt: skip
    day = 86_400
    for name, end in final.items():
        lid = atlas["mobile"] if name == "mobile" else launches[name]
        session = "demo-atlas-mobile" if name == "mobile" else f"demo-{name}"
        for k in range(13, -1, -1):  # 14 days, oldest first; cumulative values grow (U1)
            share = ((14 - k) / 14) ** 1.6  # busier lately, so the weeks differ
            model = "claude-sonnet-4-6" if name == "app" and k % 4 == 1 else "claude-opus-5-5"
            reading: dict[str, object] = {
                "model": model, "effort": end["effort"], "version": "2.1.306",
                "cost": round(float(end["cost"]) * share, 2),  # type: ignore[arg-type]
                "lines_added": int(int(end["lines_added"]) * share),  # type: ignore[call-overload]
                "lines_removed": int(int(end["lines_removed"]) * share),  # type: ignore[call-overload]
                "duration_ms": int(3_600_000 * 4 * share),
                "context_size": 200_000, "context_tokens": end["context_tokens"],
                "context_pct": end["context_pct"], "cur_input": 4_000, "cur_output": 900,
                "cur_cache_write": 6_000, "cur_cache_read": 30_000,
            }  # fmt: skip
            ago = last_at[name] if k == 0 else k * day + 3_600
            if name == "billing" and k == 0:  # the full window that rate-limited it
                reading |= {"five_pct": 100, "five_resets_at": epoch + 2 * 3_600 + 600,
                            "week_pct": 12, "week_resets_at": epoch + 4 * day}  # fmt: skip
            if name == "studio" and k == 0:  # the newest: the account's plan windows now
                reading |= {"five_pct": 41, "five_resets_at": epoch + 3 * 3_600,
                            "week_pct": 12, "week_resets_at": epoch + 4 * day}  # fmt: skip
            repo.record_usage(conn, lid, session, reading, ts(ago), branch_first=False)
            if name in ("app", "studio") and k > 0:  # turns Rubban saw on earlier days
                for turn in range(1 + k % 3):
                    repo.add_observation(
                        conn, launch_id=lid, source="hook:Stop", kind="turn_ended",
                        received_at=ts(ago - 600 * (turn + 1)), prompt_id=f"d{k}-{turn}",
                        claude_session_id=session,
                    )  # fmt: skip


if __name__ == "__main__":
    main()
