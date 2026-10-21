"""Run a real Rubban service over a seeded demo harbour, for board end-to-end tests.

    python tests/fixtures/board_demo.py --port 8432

Everything lives in a throwaway temp folder and a private tmux server; nothing touches the
user's real Rubban config, sessions or tmux. Users: ``owner`` and ``brother``, both with the
password in ``DEMO_PASSWORD``. Each session is a stand-in agent (``demo_agent.py``) that answers
board messages with a canned reply through the real hook path. When ``RUBBAN_E2E_INFO`` names a
file, the hook socket and spool paths are written there, so end-to-end tests can drive live state
through the real ``rub-hook`` forwarder. Each session ``<name>`` is bound to Claude session
``demo-<name>``.

The seeded states (005 adds Stopped, Stale, the models and the third permission):

harbour (the lead and six members)
    lead     Idle (no turn yet), so the room's message box is usable.
    app      Working (a tool started 40 s ago), started with ``--model=opus``.
    site     Waiting on me: a Bash permission 2 min old, started with ``--model=sonnet``.
    infra    Stale: its last signal is a tool start 3 h old (past the 2 h tool limit).
    studio   Ready to review: a turn it ended about a minute ago.
    docs     Stopped by ``rub down`` (``ended_by='cli'``) 15 min ago: no card, no process.
    billing  Failed with ``rate_limit`` (Rate-limited). Its running conversation is a plan
             conversation of the lead's "Checkout redesign plan", in plan mode 45 s ago.
atlas (no lead)
    mobile   Waiting on me: a Bash permission 3 min old.
    backend  Waiting on me: a Bash permission 10 min old (the third one, oldest first).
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
DEMO_COMMAND = 'echo "demo command" > demo.txt'  # what the stand-in dialog asks (demo_agent.py)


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
    ap.add_argument("--host", help='listen address(es): "private" = loopback + LAN/VPN addresses')
    ap.add_argument("--terminal", action="store_true", help="enable the web terminal (needs ttyd)")
    ap.add_argument("--composer", action="store_true", help="enable typing into sessions")
    ap.add_argument("--answer", action="store_true", help="allow answering permission requests")
    args = ap.parse_args()

    base = Path(tempfile.mkdtemp(prefix="rubban-e2e-"))
    sock = f"rubban-e2e-{os.getpid()}"
    os.environ.update(
        RUBBAN_CONFIG_DIR=str(base / "cfg"),
        RUBBAN_STATE_DIR=str(base / "state"),
        RUBBAN_RUNTIME_DIR=f"/tmp/rube2e-{os.getpid()}",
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
        FAKE_CLAUDE_REPLY="1", FAKE_CLAUDE_SCRIPT="start", FAKE_CLAUDE_VERSION="2.1.304",
    )  # fmt: skip

    def cleanup() -> None:
        subprocess.run(["tmux", "-L", sock, "kill-server"], capture_output=True, check=False)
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
    service += f"[composer]\nenabled = {str(args.composer).lower()}\n"
    service += f"answer_permissions = {str(args.answer).lower()}\n"
    paths.write_private_file(locs.service_config, service.encode())
    names = ["app", "site", "infra", "studio", "docs", "billing"]
    root = base / "ws"
    for n in names:
        (root / n).mkdir(parents=True, exist_ok=True)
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
    # 002: each running session is the current conversation of its member (or the lead).
    for n, lid in [*launch_ids.items(), ("lead", lead_id)]:
        member = None if n == "lead" else n
        cid = repo.create_conversation(
            conn, workspace="harbour", member=member, folder=str(base / "lead" if member is None
            else root / n), claude_session_id=f"demo-{n}", bound_source="hook", at=ts(2000),
        )  # fmt: skip
        repo.link_launch(conn, lid, cid, f"demo-{n}", at=ts(2000))
        # As `rub up` records it, so the board can say where "running" came from (Constitution V).
        repo.add_lifecycle_event(conn, cid, "started", "cli", at=ts(2000))
        repo.claim_folder(conn, folder=str(base / "lead" if member is None else root / n),
                          conversation_id=cid, launch_id=lid)  # fmt: skip
    owner = auth.create_user(conn, "owner", DEMO_PASSWORD)
    auth.create_user(conn, "brother", DEMO_PASSWORD)
    # 002: past conversations on earlier days, so history shows its date groups (invented text).
    day = 86_400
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
        cid = repo.create_conversation(
            conn, workspace="harbour", member=member, state="stopped", title=title,
            title_source="user", folder=str(base / "lead" if member is None else root / member),
            claude_session_id=f"demo-past-{member or 'lead'}-{ago}", bound_source="hook",
            at=ts(ago + 600),
        )  # fmt: skip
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
    cfg.save_workspace(locs, harbour.model_copy(update={"members": [
        m.model_copy(update={"worktrees": True}) if m.name == "studio" else m
        for m in harbour.members
    ]}))  # fmt: skip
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


if __name__ == "__main__":
    main()
