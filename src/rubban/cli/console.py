"""``rub console``: a prompt that runs rub commands and nothing else (009 US2, FR-001 to FR-009).

Each line is checked by ``consoleline`` and, when it may run, becomes ``rub <args>``: our own
interpreter running ``rubban.cli`` with the arguments as a list, never through a shell (research
C3). The command uses this terminal itself, so its colours, pickers and hidden prompts work as on
the host. Every line that runs or is refused is recorded without its output (FR-006); a run line
before its command starts, so a console ended mid-command still leaves it.

The prompt's own line editor offers no way out either (research C13): its configuration files
are never read, the keys that reach editline's command line, an editor or a suspend do nothing,
and the console cannot be suspended. Commands get an environment without the console's ``TMUX``,
so they talk to the user's tmux server, never the consoles' (C14).
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import signal
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import typer
import typer.main

from rubban import paths
from rubban.cli import consoleline as cl
from rubban.cli import out as fmt
from rubban.cli.common import JSON_OPTION, Exit, fail, locations, ready_all
from rubban.config import models as cfg
from rubban.messages import msg
from rubban.store import db, repo

HELP = {"help_option_names": ["-h", "--help"]}
# The line editor's own files are never read (research C13); the command's own environment gets
# the owner's values back.
EDITOR_RC = ("EDITRC", "INPUTRC")
# The console's own terminal-multiplexer connection is never passed on (research C14).
NOT_PASSED_ON = ("TMUX", "TMUX_PANE")
CLEAR = "\x1b[H\x1b[2J"
# ``rub``: our own interpreter and package. -P: never a ``rubban`` from the current folder first
# (``-m`` would otherwise put it at the front of the import path).
RUB = (sys.executable, "-P", "-m", "rubban.cli")
LOG_MAX = 1000

console_app = typer.Typer(context_settings=HELP, help=msg("cli:help.console"))


def child_env(environ: dict[str, str], saved: dict[str, str | None]) -> dict[str, str]:
    """The environment a console command runs with: the console's own, without its tmux
    connection, and with the owner's line-editor settings as they were before the console."""
    env = {k: v for k, v in environ.items() if k not in NOT_PASSED_ON}
    for key, value in saved.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


def complete(root: cl.Command, before: list[str], text: str) -> list[str]:
    """Tab completion (FR-008): from the CLI's own definitions. At the start, commands and
    built-ins; inside a group, its commands; after a command, its option names."""
    path, cmd = cl.resolve(root, before)
    if len(path) < len(before):
        return []  # a word that is no command: nothing follows it
    names: list[str]
    if not before:
        names = [*cl.subcommands(root), *sorted(cl.BUILTINS)]
    else:
        names = list(cl.subcommands(cmd))
    if text.startswith("-") or not names:
        names = [
            o
            for p in cmd.params
            if getattr(p, "param_type_name", "") == "option"
            for o in (*getattr(p, "opts", ()), *getattr(p, "secondary_opts", ()))
        ]
    return sorted({n for n in names if n.startswith(text)})


def lock_line_editor() -> None:
    """Bind away every key of the line editor that leads out of it (research C13), and Tab to
    completion. Only when this is a terminal."""
    import readline  # only for an interactive console; EDITRC/INPUTRC set first

    if getattr(readline, "backend", "readline") == "editline":
        readline.parse_and_bind("bind -e")  # the default emacs keys, whatever was read
        for key in ("^[x", "^[X", "^Z"):  # editline's command line (and from it vi mode), suspend
            readline.parse_and_bind(f"bind {key} ed-unassigned")
        readline.parse_and_bind("bind ^I rl_complete")
    else:
        readline.parse_and_bind("set editing-mode emacs")
        for key in ("\\ex", "\\eX", "\\C-x\\C-e", "\\C-z"):
            readline.parse_and_bind(f'"{key}": abort')
        readline.parse_and_bind("tab: complete")


def no_suspend(fd: int) -> Callable[[], None]:
    """The console cannot be stopped (Ctrl-Z): there is no shell to return to (research C13).
    Returns what puts the terminal's settings back when the console ends."""
    import termios  # POSIX terminals only

    restore: Callable[[], None] = lambda: None  # noqa: E731
    with contextlib.suppress(termios.error, OSError, ValueError):
        before = termios.tcgetattr(fd)
        restore = lambda: termios.tcsetattr(fd, termios.TCSANOW, before)  # noqa: E731
        attrs = termios.tcgetattr(fd)
        off = os.fpathconf(fd, "PC_VDISABLE")
        cc: list[Any] = attrs[6]
        # VDSUSP (delayed suspend) is BSD and macOS only.
        for index in (termios.VSUSP, getattr(termios, "VDSUSP", None)):
            if index is not None:
                cc[index] = bytes([off])
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
    signal.signal(signal.SIGTSTP, signal.SIG_IGN)
    # Ctrl-\ quits the program in front, never the console (a handler, so commands keep the
    # default).
    signal.signal(signal.SIGQUIT, _noop)
    return restore


def _noop(_signum: int, _frame: object) -> None:
    """While a command runs, Ctrl-C is the command's (research C4): the console only waits. A
    handler, never SIG_IGN, so the command starts with Ctrl-C at its default."""


@dataclass
class Console:
    root: cl.Command
    project: str | None
    user_id: str | None
    address: str
    projects: Callable[[], list[str]]
    conn: Callable[[], sqlite3.Connection]
    read: Callable[[str], str] = input
    write: Callable[[str], None] = field(default=lambda text: typer.echo(text))
    warn: Callable[[str], None] = field(default=lambda text: typer.secho(text, err=True,
                                                                         fg="yellow"))  # fmt: skip
    popen: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen
    env: dict[str, str] = field(default_factory=lambda: dict(os.environ))
    saved: dict[str, str | None] = field(default_factory=dict[str, str | None])

    def prompt(self) -> str:
        if self.project is None:
            return msg("cli:console.prompt")
        return msg("cli:console.prompt_project", project=self.project)

    def run(self) -> int:
        while True:
            try:
                line = self.read(self.prompt())
            except KeyboardInterrupt:
                self.write("")  # Ctrl-C at the prompt: a fresh line
                continue
            except EOFError:
                self.write("")
                return 0
            try:
                if self.handle(line) == "exit":
                    return 0
            except KeyboardInterrupt:
                self.write("")  # Ctrl-C while a line is being handled: back to the prompt

    def handle(self, line: str) -> str | None:
        parsed = cl.parse(line, self.project, self.root)
        if isinstance(parsed, cl.Empty):
            return None
        if isinstance(parsed, cl.Refused):
            repo.record_console_line(self.conn(), user_id=self.user_id, address=self.address,
                                     workspace=self.project, reason=parsed.reason,
                                     command=parsed.command)  # fmt: skip
            self.warn(msg(f"cli:console.refused.{parsed.reason}", **dict(parsed.params)))
            return None
        if isinstance(parsed, cl.Builtin):
            return self.builtin(parsed)
        if parsed.confirm == "down" and not self.confirm(msg("cli:console.confirm_down")):
            repo.record_console_line(self.conn(), user_id=self.user_id, address=self.address,
                                     workspace=self.project, reason="declined",
                                     command=parsed.path[0])  # fmt: skip
            self.write(msg("cli:console.not_done"))
            return None
        self.execute(parsed)
        return None

    def confirm(self, question: str) -> bool:
        try:
            return self.read(question).strip().lower() in {"y", "yes"}
        except KeyboardInterrupt, EOFError:
            return False

    def builtin(self, b: cl.Builtin) -> str | None:
        if b.name == "exit":
            return "exit"
        if b.name == "clear":
            self.write(CLEAR)
        elif b.name == "help":
            self.spawn([*b.args, "--help"])  # command names only (consoleline.help_path)
        elif b.name == "use":
            self.use(b.args)
        return None

    def use(self, args: tuple[str, ...]) -> None:
        if not args:
            self.write(msg("cli:console.use_none") if self.project is None
                       else msg("cli:console.use_now", project=self.project))  # fmt: skip
        elif args == ("-",):
            self.project = None  # no project: commands run as rub does without one
        elif len(args) == 1 and args[0] in self.projects():
            self.project = args[0]
        else:
            self.warn(msg("cli:console.use_unknown", names=", ".join(self.projects())))

    def execute(self, run: cl.Run) -> None:
        line = repo.record_console_line(self.conn(), user_id=self.user_id, address=self.address,
                                        workspace=self.project, target=run.target,
                                        argv=run.argv)  # fmt: skip
        code = self.spawn(list(run.argv))
        if code is not None:
            repo.finish_console_line(self.conn(), line, code)

    def spawn(self, args: list[str]) -> int | None:
        """``rub <args>``: our interpreter, an argument list, no shell (research C3)."""
        # Installed before the command starts: a Ctrl-C at any moment of its run is the
        # command's, never the console's.
        old = signal.signal(signal.SIGINT, _noop)
        try:
            proc = self.popen([*RUB, *args],
                              env=child_env(self.env, self.saved))  # fmt: skip
            return proc.wait()
        except OSError:
            self.warn(msg("cli:console.could_not_run"))
            return None
        finally:
            signal.signal(signal.SIGINT, old)


def _open_db() -> Callable[[], sqlite3.Connection]:
    """The state database, opened once, after the CLI's own location check (research C17)."""
    held: list[sqlite3.Connection] = []

    def get() -> sqlite3.Connection:
        if not held:
            locs, _names = ready_all(locations(), skip_unreadable=True)
            held.append(db.connect(locs.database))
        return held[0]

    return get


@console_app.callback(invoke_without_command=True)
def console(
    ctx: typer.Context,
    project: str | None = typer.Option(
        None, "--project", help=msg("cli:help.option_console_project")
    ),
    user_id: str | None = typer.Option(None, "--user-id", hidden=True),
    address: str = typer.Option("local", "--address", hidden=True),
) -> None:
    if ctx.invoked_subcommand is not None:
        return
    from rubban.cli import app  # the whole CLI, for the line rules and completion

    root: cl.Command = typer.main.get_command(app)
    locs = paths.resolve()
    if project is not None and project not in cfg.list_workspaces(locs, include_archived=True):
        fail(Exit.USAGE, "cli:errors.choose_workspace", names=", ".join(cfg.list_workspaces(locs)))
    # FR-002: the console runs in the home folder, wherever it was started, so a relative path
    # means the same thing on the board and on the host.
    os.chdir(Path.home())
    saved = {k: os.environ.get(k) for k in EDITOR_RC}
    for key in EDITOR_RC:
        os.environ[key] = os.devnull  # before readline loads (research C13)
    restore: Callable[[], None] = lambda: None  # noqa: E731
    if sys.stdin.isatty():
        restore = no_suspend(sys.stdin.fileno())
        lock_line_editor()
        import readline

        def completer(text: str, state: int) -> str | None:
            buffer = readline.get_line_buffer()[: readline.get_begidx()]
            found = complete(root, buffer.split(), text)
            return found[state] if state < len(found) else None

        readline.set_completer_delims(" \t")
        readline.set_completer(completer)
    con = Console(root=root, project=project, user_id=user_id, address=address,
                  projects=lambda: cfg.list_workspaces(paths.resolve()), conn=_open_db(),
                  saved=saved)  # fmt: skip
    con.write(msg("cli:console.welcome"))
    try:
        code = con.run()
    finally:
        restore()
    raise typer.Exit(code)


@console_app.command("log", help=msg("cli:help.console_log"))
def console_log(
    limit: int = typer.Option(50, "--limit", min=1, max=LOG_MAX, help=msg("cli:help.option_limit")),
    as_json: bool = JSON_OPTION,
) -> None:
    """The console record (FR-006), newest first, never any output."""
    conn = _open_db()()
    lines = repo.console_lines(conn, limit)
    if as_json:
        typer.echo(json.dumps([vars(x) for x in lines], ensure_ascii=False, indent=2))
        return
    if not lines:
        typer.echo(msg("cli:console.log_empty"))
        return
    from rubban.service import auth

    names = {u.id: u.username for u in auth.list_users(conn)}
    table = fmt.table("time", "user", "from", "project", "command", "result", wrap=("command",))
    for x in lines:
        who = msg("cli:console.log_host") if x.user_id is None else names.get(x.user_id, x.user_id)
        where = x.target or x.workspace or msg("cli:console.log_no_project")
        if x.outcome == "ran":
            command = "rub " + shlex.join(x.argv or ())
            code = x.exit_code
            result = (fmt.styled(msg("cli:console.log_no_status"), "unknown") if code is None
                      else fmt.styled(code, "active" if code == 0 else "bad"))  # fmt: skip
        else:
            command = x.command or msg("cli:console.log_no_command")
            result = fmt.styled(msg("cli:out.refused", reason=x.reason), "bad")
        table.add_row(fmt.dim(fmt.local_time(x.at)), who, fmt.dim(x.address), where,
                      fmt.styled(command), result)  # fmt: skip
    fmt.show(table)
