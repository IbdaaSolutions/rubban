"""The Rubban service: hook ingest, liveness reconciliation and the board.

Listeners: the owner-only Unix ingest socket, and the board on the configured private addresses
(loopback by default), every route of which requires sign-in (Constitution VIII).
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import logging
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import uvicorn

from rubban import paths
from rubban.config import models as cfg
from rubban.service import console as console_mod
from rubban.service import prs
from rubban.service.app import Board, broadcast, create_app
from rubban.service.ingest import Ingest
from rubban.service.reconcile import Reconciler
from rubban.service.terminal import TerminalProxy
from rubban.store import db, repo

log = logging.getLogger("rubban.service")
RECONCILE_EVERY = 2.0
BROADCAST_EVERY = 10.0
CONSOLE_EVERY = 1.0  # 009: consoles of ended sign-ins close within 5 s (SC-006)
PRUNE_EVERY = 24 * 3600.0  # 009 FR-006: the console record's retention, daily


def pidfile(locs: paths.Locations) -> Path:
    return locs.state / "service.pid"


def _is_rubban_service(pid: int) -> bool:
    """Only a process whose command line is the Rubban service counts (no PID-reuse accidents)."""
    r = subprocess.run(  # noqa: S603
        ["/bin/ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True
    )
    return r.returncode == 0 and "rubban.service" in r.stdout


def running_pid(locs: paths.Locations) -> int | None:
    """PID of the live Rubban service, or None. The pidfile is written only by the service that
    holds the service lock, and the PID is checked against the process command line."""
    try:
        pid = int(pidfile(locs).read_text().strip())
    except FileNotFoundError, ValueError:
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError, PermissionError:
        return None
    return pid if _is_rubban_service(pid) else None


def _lock_held(locs: paths.Locations) -> bool:
    path = locs.state / "service.lock"
    if not path.exists():
        return False
    fd = os.open(path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def wait_running(locs: paths.Locations, timeout: float = 5.0) -> int | None:
    """Wait for a starting service to publish its PID (it does so after taking the lock)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pid = running_pid(locs)
        if pid is not None:
            return pid
        time.sleep(0.05)
    return None


def listen_addresses(listen: cfg.Listen) -> list[str]:
    """The addresses the board binds. "private" means loopback plus every private-network
    address this machine has now (read from ifconfig: Rubban runs natively on macOS)."""
    if listen.host == cfg.PRIVATE:
        out = subprocess.run(
            ["/sbin/ifconfig"], capture_output=True, text=True, timeout=5, check=False
        ).stdout
        words = (ln.split() for ln in out.splitlines())
        found = [w[1] for w in words if len(w) > 1 and w[0] in ("inet", "inet6")]
        private = [a for a in found if cfg.private_address(a)]
        return list(dict.fromkeys(["127.0.0.1", "::1", *private]))
    return [listen.host] if isinstance(listen.host, str) else list(listen.host)


def board_sockets(listen: cfg.Listen) -> list[socket.socket]:
    """One listening socket per address; an address that cannot be bound is skipped and logged,
    but at least one must be (nothing is ever bound to every interface)."""
    socks: list[socket.socket] = []
    for host in listen_addresses(listen):
        try:
            family, kind, proto, _, addr = socket.getaddrinfo(
                host, listen.port, type=socket.SOCK_STREAM
            )[0]
            if not cfg.private_address(str(addr[0])):
                raise OSError(f"{addr[0]} is not a private address")
            sock = socket.socket(family, kind, proto)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            sock.bind(addr)
        except OSError as exc:
            log.warning("board not listening on %s: %s", host, exc)
            continue
        socks.append(sock)
        log.info("board listening on %s port %d", host, listen.port)
    if not socks:
        raise OSError(f"the board could not listen on any address (port {listen.port})")
    return socks


async def serve(locs: paths.Locations, workspace: str, sockets: list[socket.socket]) -> None:
    conn = db.connect(locs.database)
    service_cfg = cfg.load_service(locs.service_config)
    # 007 W9.5: the owner's own gh, looked up once now; never a path from the environment later.
    board = Board(conn=conn, locs=locs, service=service_cfg, prs=prs.Prs(prs.find_gh()))
    await asyncio.to_thread(board.claude_version)  # primed off the loop (Codex review G004-3)
    changed = asyncio.Event()

    def project_history(name: str) -> cfg.History | None:  # each project's retention (FR-006)
        try:
            return cfg.load_workspace(locs.workspaces / f"{name}.toml").history
        except cfg.ConfigError:
            return None  # unreadable config: prune nothing rather than guess (Codex G002)

    ingest = Ingest(
        conn, on_change=lambda _lid: changed.set(), history=project_history, locs=locs,
        remote=board.remote,  # Remote Control from hooks, shown on the board (research F-rc)
    )  # fmt: skip
    replayed = ingest.replay_spool(locs.spool)
    if replayed:
        log.info("replayed %d spooled events", replayed)
    server = await ingest.serve(locs.ingest_socket)
    del workspace  # one service per host: it watches every workspace with running launches
    reconciler = Reconciler(conn, "*", on_change=lambda _lid: changed.set(), locs=locs)
    if service_cfg.terminal.enabled:
        board.terminal = TerminalProxy(locs.runtime, service_cfg.terminal.idle_minutes)
    # 009: no console outlives the service that ran it, whatever the switches say now (C16).
    await asyncio.to_thread(console_mod.kill_leftovers)
    repo.prune_console_lines(conn, service_cfg.console.keep_days)
    last_prune = time.monotonic()
    if service_cfg.console.enabled and board.terminal is not None:
        board.console = console_mod.ConsoleManager(
            service_cfg.terminal.idle_minutes, board.terminal
        )
    web = uvicorn.Server(
        uvicorn.Config(
            create_app(board),
            log_level="warning",
            proxy_headers=False,  # forwarded headers are handled by Rubban, trusted proxies only
            ws_max_size=1024 * 1024,
        )
    )
    web.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    web_task = asyncio.create_task(web.serve(sockets=sockets))

    async def watch_consoles(manager: console_mod.ConsoleManager) -> None:
        # Its own task, so a slow reconcile never delays a sign-out closing a console.
        while True:
            try:
                await manager.tick(conn)
            except Exception:
                log.exception("console check failed; trying again")
            await asyncio.sleep(CONSOLE_EVERY)

    consoles_task = (
        asyncio.create_task(watch_consoles(board.console)) if board.console is not None else None
    )
    last_broadcast = 0.0
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        while not stop.is_set():
            # Hooks that ran while the socket was not yet open (or briefly busy) spooled their
            # events; draining every tick means nothing waits for the next restart.
            ingest.replay_spool(locs.spool)
            ingest.flush_usage()  # a held usage change past its interval (its timer's backstop)
            await reconciler.tick_async()  # tmux reads in a worker thread (W2)
            live = repo.live_launch_ids(conn)
            board.remote.keep_only(live)  # ended: its link is forgotten
            ingest.keep_only_usage(live)  # and its usage interval and pane id
            if board.composer is not None:
                board.composer.keep_only(live)  # and its mutexes and Escape cooldown
            if board.terminal is not None:
                await board.terminal.stop_idle()
            if time.monotonic() - last_prune >= PRUNE_EVERY:
                repo.prune_console_lines(conn, service_cfg.console.keep_days)
                last_prune = time.monotonic()
            # Push on every change, and at least every BROADCAST_EVERY: time alone moves lanes
            # (Working -> Unknown "stale") and ends sign-ins, and broadcast() closes the live
            # sockets of sessions that expired or were revoked (also via the CLI).
            if changed.is_set() or time.monotonic() - last_broadcast >= BROADCAST_EVERY:
                changed.clear()
                last_broadcast = time.monotonic()
                await broadcast(board)
                if board.terminal is not None:
                    await board.terminal.close_dead_sessions(board.conn)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(_first(stop, changed), RECONCILE_EVERY)
    finally:
        web.should_exit = True
        with contextlib.suppress(Exception):
            await asyncio.wait_for(web_task, 5)
        if consoles_task is not None:
            consoles_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await consoles_task
        if board.console is not None:
            await board.console.end_all()
        else:
            await asyncio.to_thread(console_mod.kill_leftovers)
        if board.terminal is not None:
            await board.terminal.stop_all()
        server.close()
        await server.wait_closed()
        locs.ingest_socket.unlink(missing_ok=True)
        for sock in sockets:
            sock.close()
        conn.close()


class AlreadyRunningError(RuntimeError):
    pass


async def _first(*events: asyncio.Event) -> None:
    waiters = [asyncio.create_task(e.wait()) for e in events]
    try:
        await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
    finally:  # also when wait_for() cancels us on timeout: no waiter outlives the call
        for w in waiters:
            w.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)


def run_foreground(locs: paths.Locations, workspace: str) -> None:
    """Run the service. Exactly one per host: an exclusive lock held for the whole run means a
    second copy (e.g. two quick `rub up`s) exits at once instead of serving twice."""
    paths.ensure_private_dir(locs.state)
    lock_fd = os.open(locs.state / "service.lock", os.O_RDWR | os.O_CREAT, paths.FILE_MODE)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise AlreadyRunningError from exc
        # Bind first: the pidfile says "running" only once the board can be reached, so a
        # start that cannot listen is reported as failed (akhiq T090 cycle 4 W3).
        sockets = board_sockets(cfg.load_service(locs.service_config).listen)
        paths.write_private_file(pidfile(locs), str(os.getpid()).encode())
        try:
            asyncio.run(serve(locs, workspace, sockets))
        finally:
            with contextlib.suppress(FileNotFoundError):
                if pidfile(locs).read_text().strip() == str(os.getpid()):
                    pidfile(locs).unlink()
    finally:
        os.close(lock_fd)


def start_detached(locs: paths.Locations, workspace: str) -> int | None:
    """Start the service in the background (survives the CLI and the terminal). Returns its
    PID once it is up and listening, or None if it did not come up (see service.log)."""
    log_path = locs.state / "service.log"
    paths.ensure_private_dir(log_path.parent)
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, paths.FILE_MODE)
    try:
        proc = subprocess.Popen(  # noqa: S603 — our own interpreter and module
            [sys.executable, "-m", "rubban.service", "--workspace", workspace],
            stdin=subprocess.DEVNULL,
            stdout=fd,
            stderr=fd,
            start_new_session=True,
            env=os.environ.copy(),
        )
    finally:
        os.close(fd)
    # The service writes its own pidfile once it holds the service lock; wait for that, so a
    # `rub down` right after `rub up` always finds it and a losing duplicate never overwrites it.
    pid = wait_running(locs)
    if pid is None and proc.poll() is None:
        pid = wait_running(locs, timeout=10.0)  # slow start, still alive: give it longer
    return pid


def stop(locs: paths.Locations, timeout: float = 5.0) -> bool:
    """Stop the service and wait for it to exit."""
    pid = running_pid(locs)
    if pid is None and _lock_held(locs):
        pid = wait_running(locs)  # a service is starting: wait for it, then stop it
    if pid is None:
        return False
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        # If the service is our own child (tests, `serve --detach` in one process), reap it:
        # an exited-but-unreaped child still answers kill(pid, 0).
        with contextlib.suppress(ChildProcessError):
            if os.waitpid(pid, os.WNOHANG)[0] == pid:
                return True
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False  # still alive after the timeout: say so, never claim it stopped
