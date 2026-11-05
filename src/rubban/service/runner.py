"""The Rubban service: hook ingest, liveness reconciliation and the board.

Listeners: the owner-only Unix ingest socket, and the board on the configured private addresses
(loopback by default), every route of which requires sign-in (Constitution VIII).
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import ipaddress
import json
import logging
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

import uvicorn

import rubban
from rubban import autostart, hostos, paths
from rubban.config import models as cfg
from rubban.launch import conversation, tmux
from rubban.service import console as console_mod
from rubban.service import prs, server_routes
from rubban.service.app import Board, broadcast, create_app
from rubban.service.ingest import Ingest
from rubban.service.live import project_config
from rubban.service.reconcile import Reconciler
from rubban.service.terminal import Terminals
from rubban.store import db, repo

log = logging.getLogger("rubban.service")
RECONCILE_EVERY = 2.0
BROADCAST_EVERY = 10.0
CONSOLE_EVERY = 1.0  # 009: consoles of ended sign-ins close within 5 s (SC-006)
PRUNE_EVERY = 24 * 3600.0  # 009 FR-006: the console record's retention, daily
AUTO_CLOSE_EVERY = 15 * 60.0  # 013 FR-022: idle conversations close within 15 minutes
LOCK_FD_ENV = "RUBBAN_SERVICE_LOCK_FD"  # 015: the lock a restart in place hands to its new image


def pidfile(locs: paths.Locations) -> Path:
    return locs.state / "service.pid"


def _is_rubban_service(pid: int) -> bool:
    """Only a process whose command line is the Rubban service counts (no PID-reuse accidents):
    the detached ``python -m rubban.service``, or ``rub serve`` in the foreground."""
    r = subprocess.run(  # noqa: S603
        ["/bin/ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True
    )
    if r.returncode != 0:
        return False
    words = r.stdout.split()
    foreground = "serve" in words and any(
        w in ("rub", "rubban.cli") or w.endswith("/rub") for w in words
    )
    return "rubban.service" in words or foreground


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
    address this machine has now (``ifconfig`` on macOS, ``ip`` on Linux)."""
    if listen.host == cfg.PRIVATE:
        found = [addr for _iface, addr in hostos.interface_addresses()]
        private = [a for a in found if cfg.private_address(a)]
        return list(dict.fromkeys(["127.0.0.1", "::1", *private]))
    return [listen.host] if isinstance(listen.host, str) else list(listen.host)


def board_sockets(
    listen: cfg.Listen, failed: list[tuple[str, int]] | None = None
) -> list[socket.socket]:
    """One listening socket per address; an address that cannot be bound is skipped, logged and
    added to ``failed``, but at least one must be (nothing is ever bound to every interface)."""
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
            # Listening now, not when uvicorn starts serving: the pidfile written next must
            # mean "reachable" (W3); Linux refuses a connection to a bound socket until then.
            sock.listen(2048)
        except OSError as exc:
            log.warning("board not listening on %s: %s", host, exc)
            if failed is not None:
                failed.append((host, listen.port))
            continue
        socks.append(sock)
        log.info("board listening on %s port %d", host, listen.port)
    if not socks:
        raise OSError(f"the board could not listen on any address (port {listen.port})")
    return socks


def _url(host: str, port: int) -> str:
    return f"http://[{host}]:{port}/" if ":" in host else f"http://{host}:{port}/"


def _loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return host == "localhost"


def _pick(hosts: Sequence[str]) -> str:
    """A loopback address when there is one (the host's own browser always reaches it), else
    the first."""
    return next((h for h in hosts if _loopback(h)), hosts[0])


def board_url(listen: cfg.Listen) -> str:
    """The configured address, for when no running service has recorded what it bound: a
    loopback entry when the list has one (loopback for "private", always among its addresses),
    else the first; in brackets when it is IPv6 (012 FR-001)."""
    hosts = (listen.host,) if isinstance(listen.host, str) else listen.host
    hosts = tuple("127.0.0.1" if h == cfg.PRIVATE else h for h in hosts)
    return _url(_pick(hosts), listen.port)


def addresses_file(locs: paths.Locations) -> Path:
    """Beside the pidfile: the addresses the running service actually bound, and its PID."""
    return locs.state / "service.addresses"


def _bound(sockets: list[socket.socket]) -> list[tuple[str, int]]:
    return [(str(s.getsockname()[0]), int(s.getsockname()[1])) for s in sockets]


def listening_url(locs: paths.Locations) -> str | None:
    """The board's address as the running service recorded it (Principle V: an address it
    really listens on, never one it could not bind); None when no running service recorded
    one (not running, or a record left by another process)."""
    try:
        data = json.loads(addresses_file(locs).read_text(encoding="utf-8"))
        pid, bound = int(data["pid"]), [(str(h), int(p)) for h, p in data["addresses"]]
    except OSError, ValueError, KeyError, TypeError:
        return None
    if not bound or pid != running_pid(locs):
        return None
    host = _pick([h for h, _p in bound])
    return _url(host, next(p for h, p in bound if h == host))


def running_install(locs: paths.Locations) -> tuple[str | None, str | None] | None:
    """(version, python) of the running service as it recorded them; (None, None) for a service
    from before 015, which recorded neither; None when no running service recorded anything."""
    try:
        data = json.loads(addresses_file(locs).read_text(encoding="utf-8"))
        pid = int(data["pid"])
    except OSError, ValueError, KeyError, TypeError:
        return None
    if pid != running_pid(locs):
        return None
    version, python = data.get("version"), data.get("python")
    return (version if isinstance(version, str) else None,
            python if isinstance(python, str) else None)  # fmt: skip


def foreign_version(locs: paths.Locations) -> str | None:
    """The running service's version when it is not this install at this version (another
    interpreter, or this one before an upgrade); "unknown" for one from before 015. None when it
    is ours or none runs."""
    found = running_install(locs)
    if found is None:
        return None
    version, python = found
    # Ours only when both match: the same install upgraded in place keeps its interpreter's path
    # but must still replace a server left running from before the upgrade.
    if python == os.path.abspath(sys.executable) and version == rubban.__version__:
        return None
    return version or "unknown"


def service_url(locs: paths.Locations) -> str | None:
    """What `rub up`/`down` print: the recorded address of the running service, else the
    configured one (None when the settings cannot be read: the service then refuses to start
    too, and says why in its log)."""
    recorded = listening_url(locs)
    if recorded is not None:
        return recorded
    try:
        return board_url(cfg.load_service(locs.service_config).listen)
    except cfg.ConfigError:
        return None


async def serve(locs: paths.Locations, workspace: str | None, sockets: list[socket.socket]) -> bool:
    """Serve until stopped. True when the stop was a "Restart server now" (015 research D6)."""
    conn = db.connect(locs.database)
    service_cfg = cfg.load_service(locs.service_config)
    # 007 W9.5: the owner's own gh, looked up once now; never a path from the environment later.
    board = Board(conn=conn, locs=locs, service=service_cfg, prs=prs.Prs(prs.find_gh()))
    stop = asyncio.Event()
    restart = False

    def request_restart() -> None:
        nonlocal restart
        restart = True
        stop.set()

    board.restart = request_restart
    # None: the first tick reads the file again, so an edit saved while this start was reading
    # it is never missed (the settings above may predate it).
    board.settings_seen = None
    started = time.monotonic()
    supervised = os.environ.get(autostart.SUPERVISED_ENV) == "1"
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
    # One service per host: it watches every project with running launches, and serves the
    # board with none at all (012 FR-002), so the project it was started for is not needed.
    del workspace
    reconciler = Reconciler(conn, "*", on_change=lambda _lid: changed.set(), locs=locs)
    if service_cfg.terminal.enabled:
        board.terminal = Terminals()
    # 009: no console outlives the service that ran it, whatever the switches say now (C16).
    await asyncio.to_thread(console_mod.kill_leftovers)
    # 016: viewer sessions a service that died could not end (tmux.control_argv).
    with contextlib.suppress(tmux.TmuxError, OSError):
        await asyncio.to_thread(tmux.kill_orphan_viewers)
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
    last_auto_close: float | None = None  # None: not yet, so the first pass runs at start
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
            if time.monotonic() - last_prune >= PRUNE_EVERY:
                repo.prune_console_lines(conn, service_cfg.console.keep_days)
                last_prune = time.monotonic()
            # 015 research D7: trust and access changed in the file (the board, `rub server`, an
            # editor) apply now; listening stays what this process bound.
            seen = _mtime(locs.service_config)
            if seen != board.settings_seen:
                board.settings_seen = seen
                try:
                    saved = await asyncio.to_thread(cfg.load_service, locs.service_config)
                    if board.access is not None:
                        await board.access.refresh_own()  # for recheck() of open sockets
                    if _mtime(locs.service_config) != seen:
                        # changed again while it was read (a board save that applied its own,
                        # newer settings): this read is stale; the next tick reads it anew
                        board.settings_seen = None
                    else:
                        server_routes.apply(board, saved)  # no await since the check
                        log.info("service settings reloaded")
                except cfg.ConfigError as exc:
                    log.warning("service settings not reloaded: %s %s", exc.code, exc.detail)
            if supervised and time.monotonic() - started > autostart.STABLE_AFTER:
                supervised = False
                autostart.clear_supervised_starts(locs)  # ran long enough: not a crash loop
            if last_auto_close is None or time.monotonic() - last_auto_close >= AUTO_CLOSE_EVERY:
                last_auto_close = time.monotonic()
                if auto_close_all(board):
                    changed.set()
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
    return restart


def _mtime(path: Path) -> float | None:
    try:
        return path.stat().st_mtime
    except OSError:
        return None


def auto_close_all(board: Board) -> int:
    """013 FR-021, FR-022: one auto-close pass over every project that turned it on; how many
    conversations it closed. A project that fails is logged and the others still run."""
    closed = 0
    for name in board.active_projects():
        ws = project_config(board, name)
        if ws is None or ws.tickets.auto_close_days is None:
            continue
        try:
            closed += len(conversation.auto_close(board.conn, ws))
        except Exception:
            log.exception("auto-close failed for a project; trying again later")
    return closed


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


def run_foreground(
    locs: paths.Locations,
    workspace: str | None = None,
    on_listening: Callable[[], None] | None = None,
) -> None:
    """Run the service. Exactly one per host: an exclusive lock held for the whole run means a
    second copy (e.g. two quick `rub up`s) exits at once instead of serving twice.
    ``on_listening`` runs once the board's sockets are bound and recorded, before serving.
    Raises AlreadyRunningError, OSError (no address could be bound) or cfg.ConfigError."""
    paths.ensure_private_dir(locs.state)
    lock_fd = _inherited_lock(locs)  # a restart in place keeps the lock it already holds (D14 4)
    supervised = os.environ.get(autostart.SUPERVISED_ENV) == "1"
    if lock_fd is None and supervised and not autostart.note_supervised_start(locs):
        log.error("restarting too often under the login job; not starting again")
        return  # exit 0: launchd stops restarting it (research D5)
    if lock_fd is None:
        lock_fd = os.open(locs.state / "service.lock", os.O_RDWR | os.O_CREAT, paths.FILE_MODE)
    restart = False
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise AlreadyRunningError from exc
        # Bind first: the pidfile says "running" only once the board can be reached, so a
        # start that cannot listen is reported as failed (akhiq T090 cycle 4 W3). What was
        # bound is recorded before the pidfile, so a running service always has its record.
        failed: list[tuple[str, int]] = []  # recorded: what this start tried and could not bind
        sockets = board_sockets(cfg.load_service(locs.service_config).listen, failed)
        # version and python: which Rubban install runs this server (the desktop app checks
        # that the server it controls is its own).
        record = {"pid": os.getpid(), "addresses": _bound(sockets), "failed": failed,
                  "version": rubban.__version__,
                  "python": os.path.abspath(sys.executable)}  # fmt: skip
        paths.write_private_file(addresses_file(locs), json.dumps(record).encode())
        paths.write_private_file(pidfile(locs), str(os.getpid()).encode())
        try:
            if on_listening is not None:
                on_listening()
            restart = asyncio.run(serve(locs, workspace, sockets))
        finally:
            with contextlib.suppress(FileNotFoundError):
                if not restart and pidfile(locs).read_text().strip() == str(os.getpid()):
                    pidfile(locs).unlink()
                    addresses_file(locs).unlink(missing_ok=True)
    finally:
        if not restart:
            os.close(lock_fd)
    if restart:
        _restart_in_place(lock_fd)


def _inherited_lock(locs: paths.Locations) -> int | None:
    """The service lock a restart in place handed over, or None (and the variable is dropped,
    so nothing the service starts inherits it). Only a descriptor of this state folder's
    ``service.lock`` counts: a stale or stray number naming another file must not stand in for
    the lock, or a second service could run beside the first."""
    raw = os.environ.pop(LOCK_FD_ENV, None)
    if raw is None or not raw.isdigit():
        return None
    fd = int(raw)
    try:
        held, lock = os.fstat(fd), os.stat(locs.state / "service.lock")
    except OSError:
        return None
    if (held.st_dev, held.st_ino) != (lock.st_dev, lock.st_ino):
        return None
    os.set_inheritable(fd, False)
    return fd


def _restart_in_place(lock_fd: int) -> None:
    """015 research D6, D14 4: the same process, a fresh image, the lock still held. The command
    is the canonical service entry point, whatever started this one (``rub serve`` too)."""
    os.set_inheritable(lock_fd, True)
    os.environ[LOCK_FD_ENV] = str(lock_fd)
    log.info("restarting in place")
    for handler in logging.getLogger().handlers:
        with contextlib.suppress(Exception):
            handler.flush()
    try:
        argv = autostart.service_command()  # the same entry point and flags as the login job
        os.execv(argv[0], argv)  # noqa: S606
    except OSError:
        log.exception("restart in place failed")
        os._exit(1)  # a supervisor (login job) starts it again


def start_detached(locs: paths.Locations, workspace: str | None = None) -> int | None:
    """Start the service in the background (survives the CLI and the terminal). Returns its
    PID once it is up and listening, or None if it did not come up (see service.log). With no
    ``workspace`` it starts for the board alone (012 FR-001, FR-002)."""
    named = ["--workspace", workspace] if workspace else []
    log_path = locs.state / "service.log"
    paths.ensure_private_dir(log_path.parent)
    fd = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, paths.FILE_MODE)
    try:
        proc = subprocess.Popen(  # noqa: S603 — our own interpreter and module
            [sys.executable, "-m", "rubban.service", *named],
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
