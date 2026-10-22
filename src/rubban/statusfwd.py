"""The status-line wrapper: the owner's own status line first, then one allow-listed reading.

Claude Code runs a status-line command with one JSON object on stdin at start and after each
update, and shows the command's stdout as the session's bottom line (008 research U1). Rubban's
launch settings name this wrapper there (U2). It:

1. reads all of stdin, through EOF, with no deadline (Claude Code closes it after the JSON, U9);
2. finds ``--owner-command=`` with a tolerant scan, before anything else is parsed, and runs
   the owner's own status-line command, if there is one, exactly as Claude Code would have
   (``/bin/sh -c``, same cwd and environment, the identical stdin bytes), in its own process
   group. Its stdout is copied to ours unchanged and its stderr dropped. After OWNER_TIMEOUT the
   group is killed, and its shell by pid too (it may have left its group), reaped within
   TERM_GRACE at most, and what it printed so far stays printed. Nothing here waits without a
   bound: a process that left the group and holds our pipe is never waited for;
3. only then, and inside ``try/except BaseException`` (the rest of the argv is parsed there, so
   a malformed argv costs only the telemetry): if the input is at most MAX_INPUT and a
   JSON object, it sends a dedicated minimal envelope (U3) to Rubban's ingest socket with a short
   timeout. Never a spool, never a retry, never any output;
4. exits 0.

A SIGTERM (Claude Code cancels an in-flight status line when a newer update comes) is forwarded
to the owner's process group; after up to TERM_GRACE the group, and the owner's shell by pid,
are sent SIGKILL and the shell reaped (within TERM_GRACE again at most), and the wrapper exits
0, so nothing the owner started in its group is left (U9). SIGTERM is blocked
while the owner is being started, so its group is always known when the signal is handled.

Standard library only, to start fast; its own code reaches only the AF_UNIX ingest socket and
never runs git (U7; tests/safety/test_no_forbidden_calls.py). The owner's command is the owner's
own and outside that guarantee. The raw input, paths included, goes only to the owner command.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import select
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from types import FrameType
from typing import NoReturn, cast

MAX_INPUT = 1024 * 1024  # telemetry only; the owner always gets every byte
OWNER_TIMEOUT = 10.0
SOCKET_TIMEOUT = 0.3
TERM_GRACE = 1.0  # after forwarding SIGTERM, before SIGKILL
DRAIN_TIMEOUT = 0.5  # after a kill: what the owner wrote just before it
SHELL = "/bin/sh"
KIND = "statusline"
RESETS_WINDOW = 40 * 86_400  # a reset time further than this from now is not believed

_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,79}")
_VERSION = re.compile(r"\d+\.\d+\.\d+")
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max"})

# Where each kept field is in Claude Code's input (U1, documented); nothing else is read.
FIELDS: dict[str, tuple[str, ...]] = {
    "model": ("model", "id"),
    "effort": ("effort", "level"),
    "version": ("version",),
    "cost": ("cost", "total_cost_usd"),
    "lines_added": ("cost", "total_lines_added"),
    "lines_removed": ("cost", "total_lines_removed"),
    "duration_ms": ("cost", "total_duration_ms"),
    "context_size": ("context_window", "context_window_size"),
    "context_tokens": ("context_window", "total_input_tokens"),
    "context_pct": ("context_window", "used_percentage"),
    "cur_input": ("context_window", "current_usage", "input_tokens"),
    "cur_output": ("context_window", "current_usage", "output_tokens"),
    "cur_cache_write": ("context_window", "current_usage", "cache_creation_input_tokens"),
    "cur_cache_read": ("context_window", "current_usage", "cache_read_input_tokens"),
    "five_pct": ("rate_limits", "five_hour", "used_percentage"),
    "five_resets_at": ("rate_limits", "five_hour", "resets_at"),
    "week_pct": ("rate_limits", "seven_day", "used_percentage"),
    "week_resets_at": ("rate_limits", "seven_day", "resets_at"),
}


type Rule = Callable[[object, float], object]


def _int_below(limit: int) -> Rule:
    def rule(v: object, _now: float) -> int | None:
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < limit:
            return v
        return None

    return rule


_INT_LIMIT = 10**15  # beyond any kept number; checked before an int becomes a float


def _number(v: object) -> float | None:
    """A finite number as a float. An int is bounded first: ``math.isfinite`` (and any float
    arithmetic) raises OverflowError on one too large for a float."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return float(v) if -_INT_LIMIT < v < _INT_LIMIT else None
    if isinstance(v, float) and math.isfinite(v):
        return v
    return None


def _model(v: object, _now: float) -> str | None:
    return v if isinstance(v, str) and _MODEL.fullmatch(v) else None


def _effort(v: object, _now: float) -> str | None:
    return v if isinstance(v, str) and v in EFFORTS else None


def _version(v: object, _now: float) -> str | None:
    return v if isinstance(v, str) and len(v) <= 40 and _VERSION.fullmatch(v) else None


def _cost(v: object, _now: float) -> float | None:
    x = _number(v)
    return x if x is not None and 0 <= x < 1e6 else None


def _context_pct(v: object, _now: float) -> int | None:
    # "int, 0-100" (U3); a whole-valued or fractional number is rounded, never clamped.
    x = _number(v)
    return round(x) if x is not None and 0 <= x <= 100 else None


def _plan_pct(v: object, _now: float) -> int | None:
    # May be fractional (docs); rounded, and a value above 100 is clamped (U3).
    x = _number(v)
    return min(round(x), 100) if x is not None and x >= 0 else None


def _resets(v: object, now: float) -> int | None:
    # Bounded as an int first: ``v - now`` with a float ``now`` overflows on a huge one.
    if isinstance(v, int) and not isinstance(v, bool) and -_INT_LIMIT < v < _INT_LIMIT:
        return v if abs(v - now) <= RESETS_WINDOW else None
    return None


RULES: dict[str, Rule] = {
    "model": _model,
    "effort": _effort,
    "version": _version,
    "cost": _cost,
    "lines_added": _int_below(10**12),
    "lines_removed": _int_below(10**12),
    "duration_ms": _int_below(10**12),
    "context_size": _int_below(10**9),
    "context_tokens": _int_below(10**9),
    "context_pct": _context_pct,
    "cur_input": _int_below(10**9),
    "cur_output": _int_below(10**9),
    "cur_cache_write": _int_below(10**9),
    "cur_cache_read": _int_below(10**9),
    "five_pct": _plan_pct,
    "five_resets_at": _resets,
    "week_pct": _plan_pct,
    "week_resets_at": _resets,
}


def clean(usage: object, now: float | None = None) -> dict[str, object]:
    """The allow-listed fields of a flat usage object, each passing its own rule (U3); used by
    the wrapper and again by the service's ingest. A field failing its rule is dropped alone,
    also when its rule raises (an arithmetic or conversion error); anything not a dict gives
    nothing."""
    if not isinstance(usage, dict):
        return {}
    at = time.time() if now is None else now
    raw = cast(dict[str, object], usage)
    out: dict[str, object] = {}
    for key, rule in RULES.items():
        if key in raw:
            try:
                value = rule(raw[key], at)
            except ArithmeticError, ValueError, TypeError:
                continue  # that field alone
            if value is not None:
                out[key] = value
    return out


def _dig(payload: dict[str, object], path: tuple[str, ...]) -> object:
    value: object = payload
    for key in path:
        if not isinstance(value, dict):
            return None
        value = cast(dict[object, object], value).get(key)
    return value


def usage_from(payload: dict[str, object], now: float | None = None) -> dict[str, object]:
    """The flat, validated usage reading of one status-line input."""
    return clean({k: _dig(payload, p) for k, p in FIELDS.items()}, now)


def session_id(value: object) -> str | None:
    return value if isinstance(value, str) and _UUID.fullmatch(value) else None


def envelope(payload: dict[str, object], token: str, launch: str) -> dict[str, object] | None:
    """The dedicated statusline envelope (U3): no hook fields, no paths. None without a session
    id in UUID form: there is nothing to key the reading by."""
    sid = session_id(payload.get("session_id"))
    if sid is None:
        return None
    return {
        "v": 2,
        "kind": KIND,
        "launch": launch,
        "token": token,
        "received_at": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "session_id": sid,
        "usage": usage_from(payload),
    }


def _send(line: bytes, sock_path: str) -> None:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(SOCKET_TIMEOUT)
    try:
        s.connect(sock_path)
        s.sendall(line)
    finally:
        s.close()


def _write_out(data: bytes) -> None:
    view = memoryview(data)
    while view:
        try:
            n = os.write(1, view)
        except InterruptedError:
            continue
        except OSError:
            return  # nobody reads our stdout any more
        view = view[n:]


# The owner's process group while it runs, for the SIGTERM handler.
_owner_group: list[int] = []


def _unblock_term() -> None:
    """In the owner's child, before exec: the mask blocked around Popen is inherited."""
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})


def run_owner(command: str, data: bytes) -> None:
    """The owner's status line, as Claude Code would run it, its stdout copied as it arrives."""
    # Blocked until the group is recorded: a SIGTERM in between would otherwise find no group
    # and leave the owner running (U9). It is delivered as soon as the mask is restored.
    old = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
    try:
        proc = subprocess.Popen(  # noqa: S603 — the owner's own command, as Claude Code runs it
            [SHELL, "-c", command],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            process_group=0,
            preexec_fn=_unblock_term,  # single-threaded here; it only resets the signal mask
        )
        _owner_group.append(proc.pid)
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, old)
    assert proc.stdin is not None and proc.stdout is not None
    deadline = time.monotonic() + OWNER_TIMEOUT
    in_fd, out_fd = proc.stdin.fileno(), proc.stdout.fileno()
    os.set_blocking(in_fd, False)
    pending = memoryview(data)
    writing = bool(pending)
    if not writing:
        proc.stdin.close()
    reading = True
    timed_out = False
    try:
        while reading or writing:
            left = deadline - time.monotonic()
            if left <= 0:
                timed_out = True
                break
            ready_r, ready_w, _ = select.select(
                [out_fd] if reading else [], [in_fd] if writing else [], [], left
            )
            if out_fd in ready_r:
                chunk = os.read(out_fd, 65536)
                if chunk:
                    _write_out(chunk)
                else:
                    reading = False
            if in_fd in ready_w:
                try:
                    n = os.write(in_fd, pending[:65536])
                    pending = pending[n:]
                except BlockingIOError:
                    pass
                except OSError:  # the owner stopped reading: like Claude Code, carry on
                    pending = pending[:0]
                if not pending:
                    writing = False
                    with contextlib.suppress(OSError):
                        proc.stdin.close()
        if not timed_out:
            try:
                proc.wait(timeout=max(deadline - time.monotonic(), 0))
            except subprocess.TimeoutExpired:
                timed_out = True
        if timed_out:
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGKILL)
            with contextlib.suppress(OSError):
                proc.kill()  # by pid: a shell that left its group is not in that group
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=TERM_GRACE)  # a bounded WNOHANG loop, never an open wait
            _drain(out_fd)
    finally:
        with contextlib.suppress(OSError):
            proc.stdin.close()
        with contextlib.suppress(OSError):
            proc.stdout.close()
        _owner_group.clear()


def _drain(fd: int) -> None:
    """What a killed owner wrote just before the kill, still in the pipe."""
    end = time.monotonic() + DRAIN_TIMEOUT
    while (left := end - time.monotonic()) > 0 and select.select([fd], [], [], left)[0]:
        chunk = os.read(fd, 65536)
        if not chunk:
            return
        _write_out(chunk)


def _telemetry(stdin: bytes, sock: str, token: str, launch: str) -> None:
    if len(stdin) > MAX_INPUT:
        return
    try:
        parsed: object = json.loads(stdin, parse_constant=lambda _c: None)  # no NaN, Infinity
    except ValueError:
        return
    if not isinstance(parsed, dict):
        return
    env = envelope(cast(dict[str, object], parsed), token, launch)
    if env is None:
        return
    _send((json.dumps(env, allow_nan=False) + "\n").encode("utf-8"), sock)


class _QuietParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:  # never print usage on the status line
        raise ValueError(message)


OWNER_FLAG = "--owner-command"


def split_owner(argv: list[str]) -> tuple[str | None, list[str]]:
    """The owner's command (the last ``--owner-command=<text>``, or ``--owner-command <text>``)
    and the rest of the argv. A plain scan that cannot fail, so nothing else in the argv can
    stop the owner's line."""
    owner: str | None = None
    rest: list[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg.startswith(OWNER_FLAG + "="):
            owner = arg[len(OWNER_FLAG) + 1 :]
        elif arg == OWNER_FLAG and i + 1 < len(argv):
            owner = argv[i + 1]
            i += 1
        else:
            rest.append(arg)
        i += 1
    return owner, rest


def run(argv: list[str], stdin: bytes) -> None:
    owner, rest = split_owner(argv)
    if owner:
        with contextlib.suppress(Exception):
            run_owner(owner, stdin)
    try:  # never delays, alters or suppresses what the owner printed
        ap = _QuietParser(add_help=False)
        ap.add_argument("--socket")
        ap.add_argument("--token")
        ap.add_argument("--launch")
        args, _ = ap.parse_known_args(rest)
        sock, token, launch = (cast(str | None, args.socket), cast(str | None, args.token),
                               cast(str | None, args.launch))  # fmt: skip
        if sock and token and launch:
            _telemetry(stdin, sock, token, launch)
    except BaseException:  # noqa: S110 — telemetry is never allowed to fail the line
        pass


def _read_stdin() -> bytes:
    """All of stdin, through EOF: the owner gets every byte, however slowly they come (U9).
    Claude Code closes it after the JSON; a cancelled line ends by SIGTERM, not by a deadline."""
    fd = sys.stdin.fileno()
    chunks: list[bytes] = []
    while True:
        try:
            chunk = os.read(fd, 65536)
        except InterruptedError:
            continue
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)


def _gone(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


def _stop_owner() -> None:
    """SIGTERM to the owner's group; up to TERM_GRACE for it to go, then SIGKILL; the owner's
    shell is reaped either way (U9)."""
    for group in list(_owner_group):
        with contextlib.suppress(OSError):
            os.killpg(group, signal.SIGTERM)
        reaped = False
        end = time.monotonic() + TERM_GRACE
        while time.monotonic() < end:
            if not reaped:
                try:
                    reaped = os.waitpid(group, os.WNOHANG)[0] == group
                except ChildProcessError:  # already reaped (by Popen.wait)
                    reaped = True
                except OSError:
                    pass
            if reaped and _gone(group):
                break
            time.sleep(0.01)
        else:
            with contextlib.suppress(OSError):
                os.killpg(group, signal.SIGKILL)
            with contextlib.suppress(OSError):
                os.kill(group, signal.SIGKILL)  # the shell itself, should it have left its group
        if not reaped:
            _reap(group, TERM_GRACE)


def _reap(pid: int, budget: float) -> bool:
    """Wait for ``pid`` to exit, ``WNOHANG`` in a loop, ``budget`` seconds at most."""
    end = time.monotonic() + budget
    while True:
        try:
            if os.waitpid(pid, os.WNOHANG)[0] == pid:
                return True
        except ChildProcessError:
            return True  # already reaped
        except OSError:
            return False
        if time.monotonic() >= end:
            return False
        time.sleep(0.01)


def _on_term(_signum: int, _frame: FrameType | None) -> None:
    with contextlib.suppress(BaseException):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)  # a repeat never interrupts the stop
        _stop_owner()
    os._exit(0)


def main() -> None:
    signal.signal(signal.SIGTERM, _on_term)
    with contextlib.suppress(BaseException):
        argv = sys.argv[1:]
        stdin = b""
        with contextlib.suppress(OSError, ValueError):
            stdin = _read_stdin()
        run(argv, stdin)
    with contextlib.suppress(BaseException):
        sys.stdout.flush()
    os._exit(0)  # a status line's exit code is never anything but 0


if __name__ == "__main__":
    main()
