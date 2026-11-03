"""Start at login: the per-user job that runs the service, and the app's own login item (015 US2,
research D5, D14).

Per user only, after the user signs in (never a system-wide job, never before sign-in: the
user's Claude sign-in is only there then, Constitution I). Rubban writes exactly one file per
registration, marked as Rubban's, and removes only a file carrying that mark:

- macOS: ``~/Library/LaunchAgents/rubban.server.plist`` (and ``rubban.app.plist``), loaded into
  the user's GUI domain with ``launchctl``;
- Linux: ``~/.config/systemd/user/rubban.service`` (``systemctl --user``), and
  ``~/.config/autostart/rubban.desktop`` for the app.

The job runs the service in the foreground for the board alone and restarts it after a crash,
never after a deliberate stop (the service exits 0 on SIGTERM). Stopping it never stops agents:
launchd abandons the process group, systemd kills only the main process.
"""

from __future__ import annotations

import json
import os
import plistlib
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

from rubban import hostos, paths

SERVER_LABEL: Final = "rubban.server"
APP_LABEL: Final = "rubban.app"
MARKER: Final = "RubbanManaged"  # plist key; "# Managed by Rubban" in the Linux files
LINUX_MARK: Final = "# Managed by Rubban (rub autostart). Rubban removes only files with this line."
SUPERVISED_ENV: Final = "RUBBAN_SUPERVISED"  # set by the job: the crash-loop limit applies
APP_LAUNCHER_ENV: Final = "RUBBAN_APP_LAUNCHER"  # set by the app's launcher: what to register
APP_BUNDLE_ID: Final = "io.github.rubban.desktop"  # the macOS app; login items show its name
UNIT: Final = "rubban.service"
THROTTLE_SECONDS: Final = 15
MAX_STARTS: Final = 5  # within STARTS_WINDOW, under the job (macOS: launchd has no limit)
STARTS_WINDOW: Final = 300.0
STABLE_AFTER: Final = 60.0  # a run this long clears the record of starts
FAILED_TOO_OFTEN: Final = "restarting_too_often"
# PYTHONNOUSERSITE: the desktop app sets it, so its server never reads ~/.local packages.
_ENV_PASSED: Final = ("PATH", "LANG", "LC_ALL", "RUBBAN_CONFIG_DIR", "RUBBAN_STATE_DIR",
                      "RUBBAN_RUNTIME_DIR", "RUBBAN_I18N_DIR", "PYTHONNOUSERSITE")  # fmt: skip


class JobError(RuntimeError):
    """The job manager refused the registration (it is removed again), or the server did not
    come up under it."""


class StillRunningError(RuntimeError):
    """The server running outside the login job did not stop, so the job was not started."""


@dataclass(frozen=True)
class Registration:
    """A file Rubban would write: where, what, and the command it runs (shown first)."""

    file: Path
    content: bytes
    command: list[str]


# --- where ---------------------------------------------------------------------------------------


def _config_home() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def server_file() -> Path:
    if hostos.MACOS:
        return Path.home() / "Library/LaunchAgents" / f"{SERVER_LABEL}.plist"
    return _config_home() / "systemd/user" / UNIT


def app_file() -> Path:
    if hostos.MACOS:
        return Path.home() / "Library/LaunchAgents" / f"{APP_LABEL}.plist"
    return _config_home() / "autostart/rubban.desktop"


def service_command() -> list[str]:
    """This interpreter, the service module: what the job runs (no shell, no profile)."""
    return [sys.executable, "-P", "-m", "rubban.service"]


def app_launcher() -> str | None:
    """The installed app's launcher, when this process runs from one (its launcher says so)."""
    found = os.environ.get(APP_LAUNCHER_ENV)
    return found if found and Path(found).exists() else None


def job_environment(locs: paths.Locations | None = None) -> dict[str, str]:
    """The tool search path and Rubban folder overrides the user has now (research D5). With
    ``locs``, the config and state folders this registration found are pinned too: the job's
    environment (launchd's, the systemd user manager's) may lack the XDG_* variables that
    chose them, and would open another database."""
    env = {k: os.environ[k] for k in _ENV_PASSED if os.environ.get(k)}
    if locs is not None:
        env["RUBBAN_CONFIG_DIR"] = str(locs.config)
        env["RUBBAN_STATE_DIR"] = str(locs.state)
    env[SUPERVISED_ENV] = "1"
    return env


# --- what ----------------------------------------------------------------------------------------


def server_registration(locs: paths.Locations) -> Registration:
    cmd = service_command()
    env = job_environment(locs)
    log = str(locs.state / "service.log")
    if hostos.MACOS:
        plist = {
            "Label": SERVER_LABEL,
            MARKER: True,
            "ProgramArguments": cmd,
            "EnvironmentVariables": env,
            "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False},  # a crash restarts it; a stop (exit 0) not
            "ThrottleInterval": THROTTLE_SECONDS,
            "AbandonProcessGroup": True,  # stopping the job never signals what it started
            "ProcessType": "Interactive",
            "StandardOutPath": log,
            "StandardErrorPath": log,
        }
        if app_launcher():  # registered from the app: listed under its name, not "python3"
            plist["AssociatedBundleIdentifiers"] = [APP_BUNDLE_ID]
        return Registration(server_file(), plistlib.dumps(plist), cmd)
    lines = [
        LINUX_MARK,
        "[Unit]",
        "Description=Rubban board service",
        f"StartLimitIntervalSec={int(STARTS_WINDOW)}",
        f"StartLimitBurst={MAX_STARTS}",
        "",
        "[Service]",
        "Type=simple",
        f"ExecStart={shlex.join(cmd)}",
        *(f"Environment={shlex.quote(f'{k}={v}')}" for k, v in env.items()),
        "Restart=on-failure",
        "RestartSec=5",
        "KillMode=process",  # stopping the unit never kills the tmux server it started
        f"StandardOutput=append:{log}",
        f"StandardError=append:{log}",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ]
    return Registration(server_file(), "\n".join(lines).encode(), cmd)


def app_registration() -> Registration | None:
    launcher = app_launcher()
    if launcher is None:
        return None
    cmd = [launcher, "--at-login"]
    if hostos.MACOS:
        if launcher.endswith(".app"):
            cmd = ["/usr/bin/open", "-a", launcher, "--args", "--at-login"]
        plist = {"Label": APP_LABEL, MARKER: True, "ProgramArguments": cmd, "RunAtLoad": True,
                 "AssociatedBundleIdentifiers": [APP_BUNDLE_ID]}  # fmt: skip
        return Registration(app_file(), plistlib.dumps(plist), cmd)
    entry = "\n".join([
        "[Desktop Entry]", LINUX_MARK, "Type=Application", "Name=Rubban",
        f"Exec={shlex.join(cmd)}", "X-GNOME-Autostart-enabled=true", "",
    ])  # fmt: skip
    return Registration(app_file(), entry.encode(), cmd)


def is_ours(path: Path) -> bool:
    """The file carries Rubban's mark (only such a file is ever removed or replaced)."""
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if path.suffix == ".plist":
        try:
            return plistlib.loads(data).get(MARKER) is True
        except Exception:
            return False
    return LINUX_MARK.encode() in data


class NotOursError(RuntimeError):
    """A file at Rubban's path that Rubban did not write: it is left alone."""


# --- the system's job manager ------------------------------------------------------------------


def _run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    """A job-manager command. One that is not installed (no systemd on this Linux) or hangs is
    a failed result, never a traceback: the callers report it."""
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=20, check=False)  # noqa: S603
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(argv, 127, "", str(exc))


def _domain() -> str:
    return f"gui/{os.getuid()}"


def loaded() -> bool:
    """The job manager knows the server job now (loaded, whether running or not)."""
    if hostos.MACOS:
        return _run(["/bin/launchctl", "print", f"{_domain()}/{SERVER_LABEL}"]).returncode == 0
    r = _run(["systemctl", "--user", "is-enabled", UNIT])
    return r.returncode == 0 or r.stdout.strip() in ("enabled", "static", "linked")


def _write(reg: Registration) -> None:
    if reg.file.exists() and not is_ours(reg.file):
        raise NotOursError(str(reg.file))
    reg.file.parent.mkdir(parents=True, exist_ok=True)
    tmp = reg.file.with_name(f".{reg.file.name}.tmp")
    tmp.write_bytes(reg.content)
    tmp.chmod(0o644)
    tmp.replace(reg.file)


def enable_server(locs: paths.Locations) -> None:
    """Register the job and start the server under it. A server already running outside it is
    stopped first (agents keep running), so the one that runs is the supervised one."""
    from rubban.service import runner  # avoid a cycle

    reg = server_registration(locs)
    if reg.file.exists() and not is_ours(reg.file):
        raise NotOursError(str(reg.file))  # before anything is stopped
    outside = runner.running_pid(locs) is not None and not running_under_job()
    if outside and not runner.stop(locs, timeout=10.0) and runner.running_pid(locs) is not None:
        raise StillRunningError  # before writing: a failed "on" leaves nothing registered
    _write(reg)
    clear_supervised_starts(locs)
    if hostos.MACOS:
        if loaded():
            _run(["/bin/launchctl", "bootout", f"{_domain()}/{SERVER_LABEL}"])
        done = _run(["/bin/launchctl", "bootstrap", _domain(), str(reg.file)])
        refused = [done] if done.returncode != 0 else []
    else:
        _run(["systemctl", "--user", "daemon-reload"])
        # restart, not start: a unit already running another install's command keeps running
        # it through `enable --now`; restart starts it when it is stopped, too.
        steps = [_run(["systemctl", "--user", "enable", UNIT]),
                 _run(["systemctl", "--user", "restart", UNIT])]  # fmt: skip
        refused = [r for r in steps if r.returncode != 0]
    if refused:
        # Not registered after all: shown as off, never as a job that will not run.
        if hostos.LINUX:
            _run(["systemctl", "--user", "disable", UNIT])
        reg.file.unlink(missing_ok=True)
        if hostos.LINUX:
            _run(["systemctl", "--user", "daemon-reload"])
        raise JobError((refused[0].stderr or refused[0].stdout).strip())
    if runner.wait_running(locs, timeout=15.0) is None:
        raise JobError("the server did not start under the job")  # registered; see the log


def disable_server() -> bool:
    """Remove the registration; the running server keeps running (research D14 5). False when
    there was nothing of Rubban's to remove."""
    path = server_file()
    if not path.exists():
        return False
    if not is_ours(path):
        raise NotOursError(str(path))
    if hostos.LINUX:
        _run(["systemctl", "--user", "disable", UNIT])
    elif loaded() and not running_under_job():
        # Unloaded now when nothing runs under it. A server running under it keeps running
        # (unloading would stop it); launchd keeps the job until sign-out (docs/desktop.md).
        _run(["/bin/launchctl", "bootout", f"{_domain()}/{SERVER_LABEL}"])
    path.unlink()
    if hostos.LINUX:
        _run(["systemctl", "--user", "daemon-reload"])
    return True


def enable_app() -> bool:
    reg = app_registration()
    if reg is None:
        return False
    _write(reg)
    return True


def disable_app() -> bool:
    path = app_file()
    if not path.exists():
        return False
    if not is_ours(path):
        raise NotOursError(str(path))
    path.unlink()
    return True


def running_under_job() -> bool:
    if hostos.MACOS:
        out = _run(["/bin/launchctl", "print", f"{_domain()}/{SERVER_LABEL}"]).stdout
        return "state = running" in out
    return _run(["systemctl", "--user", "is-active", UNIT]).stdout.strip() == "active"


def start(locs: paths.Locations) -> int | None:
    """Start the server (board alone): through the job when it is registered, so it runs
    supervised; otherwise detached, as ``rub up`` does. An explicit start also clears a
    "restarting too often" stop. The PID, or None if it did not come up."""
    from rubban.launch import lock
    from rubban.service import runner

    clear_supervised_starts(locs)
    if runner.running_pid(locs) is not None:
        return runner.running_pid(locs)
    # The job only when it runs this Rubban: one registered by another install (a `uv tool` rub,
    # an older app) would start that install's server instead.
    sfile = server_file()
    if sfile.exists() and is_ours(sfile) and runs_this(locs, sfile):
        if hostos.MACOS:
            if not loaded():
                _run(["/bin/launchctl", "bootstrap", _domain(), str(server_file())])
            _run(["/bin/launchctl", "kickstart", f"{_domain()}/{SERVER_LABEL}"])
        else:
            _run(["systemctl", "--user", "reset-failed", UNIT])
            _run(["systemctl", "--user", "start", UNIT])
        return runner.wait_running(locs, timeout=15.0)
    with lock.service(locs):
        return runner.running_pid(locs) or runner.start_detached(locs, None)


def stop(locs: paths.Locations) -> bool:
    """Stop the server (SIGTERM: it exits 0, so the job does not restart it). Agents keep
    running."""
    from rubban.service import runner

    return runner.stop(locs, timeout=10.0)


def restart(locs: paths.Locations) -> int | None:
    """Stop, then start. A server that does not stop is reported (StillRunningError), never
    "restarted": starting would only find the old one still running."""
    from rubban.service import runner

    if not stop(locs) and runner.running_pid(locs) is not None:
        raise StillRunningError  # a server that was already stopped just starts
    return start(locs)


def status(locs: paths.Locations) -> dict[str, object]:
    """``rub autostart status --json`` (data-model.md)."""
    from rubban.service import runner

    sfile, afile = server_file(), app_file()
    registered = sfile.exists() and is_ours(sfile)
    command_exists = ours = False
    if registered:
        cmd = _registered_command(sfile)
        command_exists = bool(cmd) and Path(cmd[0]).exists()  # its interpreter is still there
        ours = runs_this(locs, sfile)  # this install's, for these folders
    return {
        "server": {
            "registered": registered,
            "file": str(sfile),
            "command_exists": command_exists,
            "ours": ours,
            "running": runner.running_pid(locs) is not None,
            "failed": supervised_failure(locs),
        },
        "app": {
            "registered": afile.exists() and is_ours(afile),
            "file": str(afile),
            "available": app_launcher() is not None,
        },
    }


def _registered_command(path: Path) -> list[str] | None:
    """The command the registered file runs (to notice an app that moved or was updated)."""
    try:
        data = path.read_bytes()
        if path.suffix == ".plist":
            cmd = plistlib.loads(data).get("ProgramArguments")
            return [str(c) for c in cast(list[object], cmd)] if isinstance(cmd, list) else None
        for line in data.decode().splitlines():
            if line.startswith("ExecStart="):
                return shlex.split(line.removeprefix("ExecStart="))
    except Exception:
        return None
    return None


def _registered_env(path: Path) -> dict[str, str]:
    """The environment the registered file gives the job (its pinned Rubban folders)."""
    try:
        data = path.read_bytes()
        if path.suffix == ".plist":
            env = plistlib.loads(data).get("EnvironmentVariables")
            items = cast(dict[object, object], env) if isinstance(env, dict) else {}
            return {str(k): str(v) for k, v in items.items()}
        out: dict[str, str] = {}
        for line in data.decode().splitlines():
            if line.startswith("Environment="):
                for pair in shlex.split(line.removeprefix("Environment=")):
                    key, _, value = pair.partition("=")
                    out[key] = value
        return out
    except Exception:
        return {}


def runs_this(locs: paths.Locations, path: Path) -> bool:
    """Whether the registered job runs this Rubban for these folders: this interpreter, and the
    config and state folders it pinned (an older file without them pinned matches any)."""
    if _registered_command(path) != service_command():
        return False
    env = _registered_env(path)
    return all(env.get(key, str(here)) == str(here)
               for key, here in (("RUBBAN_CONFIG_DIR", locs.config),
                                 ("RUBBAN_STATE_DIR", locs.state)))  # fmt: skip


# --- the crash-loop limit under launchd (research D5) ------------------------------------------


def _starts_file(locs: paths.Locations) -> Path:
    return locs.state / "supervised-starts.json"


def _read_starts(locs: paths.Locations) -> dict[str, object]:
    try:
        data: object = json.loads(_starts_file(locs).read_text())
        return cast(dict[str, object], data) if isinstance(data, dict) else {}
    except OSError, ValueError:
        return {}


def note_supervised_start(locs: paths.Locations) -> bool:
    """Record a start under the job. False (and "restarting too often" recorded) when this is
    one start too many within the window: the service then exits 0 and is not restarted."""
    now = time.time()
    data = _read_starts(locs)
    raw = data.get("starts")
    items = cast(list[object], raw) if isinstance(raw, list) else []
    starts = [float(t) for t in items if isinstance(t, (int, float))]
    starts = [t for t in starts if now - t < STARTS_WINDOW] + [now]
    record: dict[str, object] = {"starts": starts}
    ok = len(starts) <= MAX_STARTS
    if not ok:
        record = {"starts": [], "failed": FAILED_TOO_OFTEN, "at": now}
    paths.ensure_private_dir(locs.state)
    paths.write_private_file(_starts_file(locs), json.dumps(record).encode())
    return ok


def clear_supervised_starts(locs: paths.Locations) -> None:
    _starts_file(locs).unlink(missing_ok=True)


def supervised_failure(locs: paths.Locations) -> str | None:
    failed = _read_starts(locs).get("failed")
    return failed if isinstance(failed, str) else None
