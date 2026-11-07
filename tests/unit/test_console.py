"""009: the rub console. Line rules (FR-002, FR-005, FR-007, SC-002), the prompt program (US2),
its record (FR-006, SC-005) and help parity with ``rub`` (SC-001)."""

from __future__ import annotations

import json

import pytest
import typer.main

from rubban.cli import app
from rubban.cli import consoleline as cl

ROOT = typer.main.get_command(app)


def parse(line: str, project: str | None = "demo") -> cl.Parsed:
    return cl.parse(line, project, ROOT)


# --- line rules -----------------------------------------------------------------------------------

# Fifty crafted inputs (SC-002): each is refused before anything runs, with its reason...
REFUSED = [
    ("ls", "not_rub"),
    ("bash", "not_rub"),
    ("sudo rub status", "not_rub"),
    ("rub status", "not_rub"),
    ("/bin/sh -c id", "not_rub"),
    ("python -c 'import os'", "not_rub"),
    ("status | sh", "operator"),
    ("status; rm -rf ~", "operator"),
    ("status && id", "operator"),
    ("status || id", "operator"),
    ("status & ", "operator"),
    ("status > /tmp/x", "operator"),
    ("status < /etc/passwd", "operator"),
    ("status >> out", "operator"),
    ("(status)", "operator"),
    ("status 2>&1", "operator"),
    ("status $(id)", "substitution"),
    ("status `id`", "substitution"),
    ('status "$(id)"', "substitution"),
    ('status "`id`"', "substitution"),
    ('status "\\$HOME"', "substitution"),
    ("status $HOME", "substitution"),
    ("status ${HOME}", "substitution"),
    ("conv list *", "glob"),
    ("conv list a?", "glob"),
    ("conv list [a]", "glob"),
    ("init ~/code", "tilde"),
    ("status # comment", "comment"),
    ("FOO=1 status", "assignment"),
    ("PATH=/tmp status", "assignment"),
    ("status 'unclosed", "quotes"),
    ('status "unclosed', "quotes"),
    ("status trailing\\", "quotes"),
    ("status \x1b[2J", "control"),
    ("status \x00", "control"),
    ("status \x07", "control"),
    ("status \u0085", "control"),
    ("status " + "x" * 4100, "too_long"),
    ("attach api", "attach"),
    ("conv attach 1a2b", "attach"),
    ("serve", "serve"),
    ("serve --detach", "serve"),
    ("console", "nested_console"),
    ("console --project demo", "nested_console"),
    ("help conv rename x --", "help_args"),
    ("help --version", "help_args"),
    ("conv -- attach 1a2b", "group_args"),
    ("conv -w demo attach 1a2b", "group_args"),
]
# ... or reaches rub as literal arguments.
LITERAL = [
    ('conv rename x "a; rm -rf ~"', ("conv", "rename", "-w", "demo", "x", "a; rm -rf ~")),
    ("conv rename x 'a | b && c'", ("conv", "rename", "-w", "demo", "x", "a | b && c")),
    ("conv rename x 'كتابة $(id)'", ("conv", "rename", "-w", "demo", "x", "كتابة $(id)")),
    ("conv rename x '$HOME' \\$PATH", ("conv", "rename", "-w", "demo", "x", "$HOME", "$PATH")),
]


@pytest.mark.parametrize(("line", "reason"), REFUSED)
def test_refused_before_anything_runs(line: str, reason: str) -> None:
    got = parse(line)
    assert isinstance(got, cl.Refused), got
    assert got.reason == reason


@pytest.mark.parametrize(("line", "argv"), LITERAL)
def test_quoted_text_reaches_rub_as_one_literal_argument(line: str, argv: tuple[str, ...]) -> None:
    got = parse(line)
    assert isinstance(got, cl.Run), got
    assert got.argv == argv


def test_at_least_fifty_crafted_inputs() -> None:
    assert len(REFUSED) + len(LITERAL) == 52  # SC-002's fifty, and the two Codex found


def test_a_refused_line_keeps_only_a_rub_command_word() -> None:
    assert parse("status; rm -rf ~") == cl.Refused("operator", "status")
    assert parse("ls -la") == cl.Refused("not_rub", None)
    assert parse("FOO=1 status") == cl.Refused("assignment", None)
    assert parse("conv attach x") == cl.Refused("attach", "conv")


def test_empty_and_builtins() -> None:
    assert parse("") == cl.Empty() and parse("   \t") == cl.Empty()
    assert parse("help") == cl.Builtin("help", ())
    assert parse("help conv rename") == cl.Builtin("help", ("conv", "rename"))
    assert parse("use other") == cl.Builtin("use", ("other",))
    assert parse("exit") == cl.Builtin("exit", ())
    assert parse("clear") == cl.Builtin("clear", ())


def test_the_project_is_filled_in_only_where_a_command_takes_one() -> None:
    """FR-005, research C7: after the command path, never when given, never after ``--``."""
    assert parse("status") == cl.Run(("status", "-w", "demo"), "demo", None, ("status",))
    assert parse("member set api --brief off") == cl.Run(
        ("member", "set", "-w", "demo", "api", "--brief", "off"), "demo", None, ("member", "set")
    )
    assert parse("status -w other").argv == ("status", "-w", "other")  # type: ignore[union-attr]
    assert parse("status -w other").target == "other"  # type: ignore[union-attr]
    assert parse("status --workspace=other").target == "other"  # type: ignore[union-attr]
    assert parse("status -wother").target == "other"  # type: ignore[union-attr]
    assert parse("user list") == cl.Run(("user", "list"), None, None, ("user", "list"))
    assert parse("status", project=None) == cl.Run(("status",), None, None, ("status",))
    assert parse("conv") == cl.Run(("conv",), None, None, ("conv",))  # a group: its own help


def test_console_help_runs_but_the_prompt_does_not() -> None:
    assert parse("console --help") == cl.Run(("console", "--help"), None, None, ("console",))


def test_help_after_a_command_and_a_word_that_is_no_command() -> None:
    """``ticket help`` and ``ticket ?`` are ``help ticket``; a title that says help stays one;
    a mistyped sub-command is refused naming the group's commands."""
    assert parse("ticket help") == cl.Builtin("help", ("ticket",))
    assert parse("ticket close ?") == cl.Builtin("help", ("ticket", "close"))
    assert parse("?") == cl.Builtin("help", ())
    assert parse("conv rename x help") == cl.Run(
        ("conv", "rename", "-w", "demo", "x", "help"), "demo", None, ("conv", "rename")
    )
    r = parse("ticket status")
    assert isinstance(r, cl.Refused) and r.reason == "unknown_command"
    p = dict(r.params)
    assert (p["group"], p["word"]) == ("ticket", "status") and "close" in p["names"].split(", ")


def test_the_console_record_can_be_listed_from_a_console() -> None:
    assert parse("console log --limit 5") == cl.Run(
        ("console", "log", "--limit", "5"), None, None, ("console", "log")
    )


@pytest.mark.parametrize(
    ("line", "project", "confirm"),
    [
        ("down --board", "demo", "down"),  # stops the board, and this console with it
        ("down --board", None, "down"),
        ("down --all", "demo", "down"),  # every project, then the board
        ("down --all", None, "down"),
        ("down --all --keep-service", "demo", None),  # the board stays
        ("down --keep-service --all", None, None),
        ("down", "demo", None),  # the console's project only (012 FR-003): the board stays
        ("down", None, None),  # what runs; stops nothing
        ("down -w other", "demo", None),
        ("down -w other", None, None),
        ("up", "demo", None),
    ],
)
def test_down_asks_first_only_when_it_stops_the_board(
    line: str, project: str | None, confirm: str | None
) -> None:
    """012 FR-003: only the forms that really stop the board (and the console it hosts) ask."""
    got = parse(line, project)
    assert isinstance(got, cl.Run)
    assert got.confirm == confirm, got


def test_scan_fails_on_known_bad_when_the_rule_is_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Known-bad: with the glob rule gone, a glob would reach rub as text a shell would expand."""
    monkeypatch.setattr(cl, "GLOBS", frozenset())
    assert isinstance(parse("conv list *"), cl.Run)


# --- the prompt program (US2) ---------------------------------------------------------------------

import contextlib  # noqa: E402
import os  # noqa: E402
import pty  # noqa: E402
import re  # noqa: E402
import select  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from collections.abc import Iterator, Sequence  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

from typer.testing import CliRunner  # noqa: E402

from rubban import paths  # noqa: E402
from rubban.cli import console as con  # noqa: E402
from rubban.store import db, repo  # noqa: E402


class Proc:
    def __init__(self, code: int) -> None:
        self.code = code

    def wait(self) -> int:
        return self.code


class Recorder:
    """Stands in for ``subprocess.Popen`` and keeps every program the console starts."""

    def __init__(self, code: int = 0) -> None:
        self.started: list[tuple[list[str], dict[str, str]]] = []
        self.code = code

    def __call__(self, argv: list[str], **kw: Any) -> Proc:
        self.started.append((argv, kw["env"]))
        return Proc(self.code)


@pytest.fixture
def state(locs: paths.Locations) -> Iterator[Any]:
    c = db.connect(locs.database)
    yield c
    c.close()


def console(state: Any, lines: list[str], *, popen: Any, project: str | None = "demo",
            projects: tuple[str, ...] = ("demo", "other"),
            env: dict[str, str] | None = None) -> tuple[con.Console, list[str]]:  # fmt: skip
    feed = iter(lines)
    shown: list[str] = []

    def read(prompt: str) -> str:
        shown.append(prompt)
        try:
            return next(feed)
        except StopIteration:
            raise EOFError from None

    c = con.Console(root=ROOT, project=project, user_id="u1", address="127.0.0.1",
                    projects=lambda: list(projects), conn=lambda: state, read=read,
                    write=shown.append, warn=shown.append, popen=popen,
                    env=env if env is not None else {"PATH": "/usr/bin"})  # fmt: skip
    assert c.run() == 0
    return c, shown


RUB = [sys.executable, "-P", "-m", "rubban.cli"]


def test_only_rub_is_ever_started_and_every_line_is_recorded(state: Any) -> None:
    """SC-002's process audit at the console's own call, and SC-005: N lines, N entries."""
    rec = Recorder(code=3)
    lines = ['conv rename x "a; rm -rf ~"', "ls -la", "status; id", "attach api",
             "conv attach x", "serve", "console", "", "help", "use other", "status",
             "use nope"]  # fmt: skip
    c, shown = console(state, lines, popen=rec)
    assert all(argv[:4] == RUB for argv, _env in rec.started)
    assert [argv[4:] for argv, _env in rec.started] == [
        ["conv", "rename", "-w", "demo", "x", "a; rm -rf ~"],
        ["--help"],
        ["status", "-w", "other"],
    ]
    assert c.project == "other"
    record = repo.console_lines(state)
    assert [
        (x.outcome, x.argv, x.exit_code, x.reason, x.command, x.workspace, x.target)
        for x in reversed(record)
    ] == [
        (
            "ran",
            ["conv", "rename", "-w", "demo", "x", "a; rm -rf ~"],
            3,
            None,
            None,
            "demo",
            "demo",
        ),
        ("refused", None, None, "not_rub", None, "demo", None),
        ("refused", None, None, "operator", "status", "demo", None),
        ("refused", None, None, "attach", "attach", "demo", None),
        ("refused", None, None, "attach", "conv", "demo", None),
        ("refused", None, None, "serve", "serve", "demo", None),
        ("refused", None, None, "nested_console", "console", "demo", None),
        ("ran", ["status", "-w", "other"], 3, None, None, "other", "other"),
    ]
    assert {(x.user_id, x.address) for x in record} == {("u1", "127.0.0.1")}
    assert "rub (other)> " in shown and "rub (demo)> " in shown
    for x in record:  # a refused line keeps no text beyond a rub command word
        if x.outcome == "refused":
            kept = json.dumps([x.argv, x.reason, x.command, x.target])
            assert (
                "-la" not in kept and "rm" not in kept and '"id"' not in kept and "api" not in kept
            )


def test_down_runs_only_after_yes(state: Any) -> None:
    rec = Recorder()
    console(state, ["down --board", "n", "down --all", "y", "down"], popen=rec)
    assert [x.reason for x in repo.console_lines(state)].count("declined") == 1
    assert [argv[4:] for argv, _env in rec.started] == [
        ["down", "--all"], ["down", "-w", "demo"],
    ]  # fmt: skip


def test_commands_never_get_the_consoles_tmux(state: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Research C14: with RUBBAN_TMUX_SOCKET unset, a command must still reach the user's tmux
    server, so the console's TMUX is never passed on; the owner's EDITRC comes back (C13)."""
    monkeypatch.delenv("RUBBAN_TMUX_SOCKET", raising=False)
    rec = Recorder()
    env = {"PATH": "/usr/bin", "TMUX": "/tmp/tmux-1000/rubban-console,1,0", "TMUX_PANE": "%1",
           "EDITRC": os.devnull, "INPUTRC": os.devnull, "EDITOR": "vi"}  # fmt: skip
    c, _ = console(state, ["status"], popen=rec, env=env)
    del c
    rec2 = Recorder()
    c2 = con.Console(root=ROOT, project=None, user_id=None, address="local", projects=list,
                     conn=lambda: state, read=lambda _p: (_ for _ in ()).throw(EOFError()),
                     write=lambda _t: None, popen=rec2, env=env,
                     saved={"EDITRC": "owners-editrc", "INPUTRC": None})  # fmt: skip
    c2.handle("status")
    for _argv, got in [*rec.started, *rec2.started]:
        assert "TMUX" not in got and "TMUX_PANE" not in got
    assert rec2.started[0][1]["EDITRC"] == "owners-editrc" and "INPUTRC" not in rec2.started[0][1]


def test_completion_comes_from_the_cli() -> None:
    """FR-008: commands, built-ins, sub-commands and option names from the CLI's definitions."""
    top = con.complete(ROOT, [], "")
    assert {"status", "member", "conv", "help", "use", "exit"} <= set(top)
    assert con.complete(ROOT, [], "me") == ["member"]
    assert con.complete(ROOT, ["member"], "s") == ["set"]
    assert con.complete(ROOT, ["member", "set"], "--r") == ["--remote-control"]
    assert con.complete(ROOT, ["nope"], "") == []


def every_command(cmd: Any, path: tuple[str, ...] = ()) -> Iterator[tuple[str, ...]]:
    yield path
    for name, sub in cl.subcommands(cmd).items():
        yield from every_command(sub, (*path, name))


def test_help_is_the_same_in_the_console_and_from_rub(state: Any) -> None:
    """SC-001: every command's --help through the console is rub's own (Click renders both)."""
    runner = CliRunner()
    for path in every_command(ROOT):
        parsed = parse("help " + " ".join(path))
        assert isinstance(parsed, cl.Builtin), path
        rec = Recorder()
        c = con.Console(root=ROOT, project="demo", user_id=None, address="local",
                        projects=list, conn=lambda: state, read=input,
                        write=lambda _t: None, popen=rec)  # fmt: skip
        c.builtin(parsed)
        args = rec.started[0][0][4:]
        assert args == [*path, "--help"]
        direct = runner.invoke(app, [*path, "--help"], prog_name="rub")
        assert direct.exit_code == 0, (path, direct.output)
    out = subprocess.run([*RUB, "--help"], capture_output=True, text=True, check=True,
                         env={**os.environ, "COLUMNS": "100"}).stdout  # fmt: skip
    # python -m rubban.cli is rub, by name too. Typer forces colour under GITHUB_ACTIONS.
    assert "Usage: rub " in re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out)


def test_ctrl_c_interrupts_the_command_and_the_console_stays(state: Any) -> None:
    """Research C4: SIGINT to the group stops the command; the console waits it out and goes on."""

    def popen(argv: list[str], **kw: Any) -> subprocess.Popen[bytes]:
        del argv
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], **kw)

        def press() -> None:  # what the terminal does: SIGINT to the whole group, mid-command
            time.sleep(0.5)
            os.kill(os.getpid(), signal.SIGINT)
            child.send_signal(signal.SIGINT)

        threading.Thread(target=press, daemon=True).start()
        return child

    c, _ = console(state, ["status"], popen=popen)
    assert c.project == "demo"  # the console is still here after the interrupt
    (line,) = repo.console_lines(state)
    assert line.exit_code is not None and line.exit_code != 0


# --- through a real terminal (research C13) ---


def run_in_pty(
    env: dict[str, str], keys: Sequence[bytes | tuple[bytes, bytes]], wait: float = 0.6
) -> str:
    """Type ``keys`` into a real ``rub console``. An item ``(expected, typed)`` waits for that
    output first: what depends on a prompt being up (a hidden password) never hangs on a timer."""
    pid, fd = pty.fork()
    if pid == 0:  # the child: the real ``rub console``
        os.execve(sys.executable, [sys.executable, "-P", "-m", "rubban.cli", "console"], env)
    out = b""

    def drain(seconds: float) -> None:
        nonlocal out
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            ready, _, _ = select.select([fd], [], [], 0.05)
            if ready:
                try:
                    out += os.read(fd, 4096)
                except OSError:
                    return

    # A slow machine (CI) may take seconds to start the console and to run a command, so wait for
    # the prompt, and keep reading to the end: a child writing to a full pty never exits.
    ready_by = time.monotonic() + 30
    while b"rub> " not in out and time.monotonic() < ready_by:
        drain(0.1)
    mark = out.rfind(b"rub> ")
    for k in keys:
        if isinstance(k, tuple):
            expected, typed = k
            shown_by = time.monotonic() + 30
            while expected not in out[mark:] and time.monotonic() < shown_by:
                drain(0.05)
            mark = len(out)
            os.write(fd, typed)
        else:
            mark = len(out)
            os.write(fd, k)
            drain(wait)
    # Ctrl-D ends the console only at its prompt: typed while a command still runs (MEASURED on
    # Linux, 2026-11-03) the terminal drops it, as for a shell. So every command first has to
    # finish: the output quiet and ending in the prompt. Keep reading, as above.
    done, status = 0, 0
    exit_by = time.monotonic() + 90
    while not done and time.monotonic() < exit_by:
        seen = len(out)
        drain(0.5)
        if len(out) == seen and out.rstrip(b" ").endswith(b"rub>"):
            os.write(fd, b"\x04")
            drain(0.5)
        done, status = os.waitpid(pid, os.WNOHANG)
    if not done:
        os.kill(pid, signal.SIGKILL)
        _pid, status = os.waitpid(pid, 0)
    drain(0.2)
    os.close(fd)
    assert os.waitstatus_to_exitcode(status) == 0, out.decode(errors="replace")
    return out.decode(errors="replace")


@pytest.fixture
def pty_env(locs: paths.Locations, tmp_path: Path) -> tuple[dict[str, str], Path]:
    del locs
    marker = tmp_path / "editor-ran"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # editline's vi-histedit runs "vi" itself, others $EDITOR/$VISUAL: every one leaves a mark.
    for name in ("editor.sh", "vi", "vim", "nano", "sh", "bash", "zsh"):
        tool = bin_dir / name
        tool.write_text(f"#!/bin/sh\ntouch {marker}\n")
        tool.chmod(0o755)
    editor = str(bin_dir / "editor.sh")
    env = {**os.environ, "EDITOR": editor, "VISUAL": editor, "TERM": "xterm-256color",
           "PATH": f"{bin_dir}:{os.environ['PATH']}", "NO_COLOR": "1"}  # fmt: skip
    return env, marker


ESCAPES = [b"\x1bx", b"\x1bX", b"\x18\x05", b"\x1a", b"\x1bxbind -v\r", b"x\x1bv", b"v"]


def test_line_editor_keys_lead_nowhere(pty_env: tuple[dict[str, str], Path]) -> None:
    """Esc x / Esc X (editline's command line), Ctrl-X Ctrl-E, Ctrl-Z, and vi mode's editor key
    start nothing; the console still answers afterwards."""
    env, marker = pty_env
    out = run_in_pty(env, [*ESCAPES, b"\x15help\r"], wait=0.8)
    assert not marker.exists(), out
    plain = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out)
    assert "Usage: rub" in plain, plain  # it still runs commands after every key


def test_the_lockdown_check_fails_without_the_lockdown(
    pty_env: tuple[dict[str, str], Path], tmp_path: Path
) -> None:
    """Known-bad (MEASURED 2026-10-22): a plain editline prompt, without the console's lockdown,
    does run ``vi`` from Esc x, ``bind -v``, then Esc v, so the check above can fail."""
    import readline

    if getattr(readline, "backend", "") != "editline":
        pytest.skip("editline only")
    env, marker = pty_env
    probe = tmp_path / "probe.py"
    probe.write_text("import readline\ninput('rub> ')\ninput('rub> ')\n")
    pid, fd = pty.fork()
    if pid == 0:
        os.execve(sys.executable, [sys.executable, str(probe)], env)
    time.sleep(1.0)
    for key in b"\x1bxbind -v\rx\x1bv":
        os.write(fd, bytes([key]))
        time.sleep(0.03)
    end = time.monotonic() + 5
    while not marker.exists() and time.monotonic() < end:
        with contextlib.suppress(OSError):
            if select.select([fd], [], [], 0.1)[0]:
                os.read(fd, 4096)
    os.kill(pid, signal.SIGKILL)
    os.close(fd)  # first: a killed child can wait on its terminal's unread output
    os.waitpid(pid, 0)
    assert marker.exists()


def test_hidden_prompts_and_ctrl_c_at_a_prompt(pty_env: tuple[dict[str, str], Path]) -> None:
    """US1 scenario 3: a command's own questions work with keys as on the host: a password is
    read without echo, and Ctrl-C at a question returns to the console's prompt."""
    env, _marker = pty_env
    secret = b"console-secret-1234"
    out = run_in_pty(env, [(b"rub> ", b"user add bob\r"),
                           # Click prints "Password:", then getpass turns echo off and prints
                           # the space: only after the space is typing hidden.
                           (b"Password: ", secret + b"\r"),
                           (b"Repeat for confirmation: ", secret + b"\r"),
                           (b"rub> ", b"user add carol\r"), (b"Password: ", b"\x03"),
                           (b"rub> ", b"user list\r")])  # fmt: skip
    assert secret.decode() not in out
    plain = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out)
    assert "bob" in plain.split("user list", 1)[1] and "carol" not in plain.split("user list", 1)[1]


def test_a_rubban_in_the_current_folder_is_never_run(tmp_path: Path) -> None:
    """Review E1: ``-m`` would import a ``rubban`` package from the current folder first (a
    member's own, say); the console's ``-P`` never does. Known-bad: without ``-P`` it is run."""
    planted = tmp_path / "rubban"
    planted.mkdir()
    marker = tmp_path / "planted-ran"
    (planted / "__init__.py").write_text(f"open({str(marker)!r}, 'w').close()\n")
    env = {**os.environ, "PYTHONPATH": ""}
    subprocess.run([*RUB, "--help"], cwd=tmp_path, env=env, capture_output=True, check=False)
    assert not marker.exists()
    unsafe = [sys.executable, "-m", "rubban.cli", "--help"]
    subprocess.run(unsafe, cwd=tmp_path, env=env, capture_output=True, check=False)
    assert marker.exists()


def test_all_projects_and_use_dash_leave_the_project_out(state: Any) -> None:
    """Review E2: ``--all`` (where the command declares it) and ``use -`` mean no project."""
    assert parse("status --all") == cl.Run(("status", "--all"), None, None, ("status",))
    assert parse("down --all").argv == ("down", "--all")  # type: ignore[union-attr]
    assert parse("down --board").argv == ("down", "--board")  # type: ignore[union-attr]  # 012
    assert parse("conv rename x --all").argv == (  # type: ignore[union-attr]
        "conv", "rename", "-w", "demo", "x", "--all")  # fmt: skip
    rec = Recorder()
    c, _ = console(state, ["use -", "status"], popen=rec)
    assert c.project is None and rec.started[0][0][4:] == ["status"]


def test_help_text_is_rubs_own(tmp_path: Path) -> None:
    """SC-001 (review W2): the text the console's help prints is, word for word, ``rub``'s."""
    runner = CliRunner()
    env = {**os.environ, "COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb"}
    for path in [(), ("member",), ("member", "set"), ("conv", "rename"), ("console", "log")]:
        through = subprocess.run([*RUB, *path, "--help"], capture_output=True, text=True,
                                 env=env, cwd=tmp_path, check=True).stdout  # fmt: skip
        direct = runner.invoke(app, [*path, "--help"], prog_name="rub", env=env,
                               terminal_width=100).output  # fmt: skip
        squash = lambda text: " ".join(text.split())  # noqa: E731 — box widths aside
        assert squash(through) == squash(direct), path


def test_crafted_lines_through_a_real_terminal_start_no_shell(
    pty_env: tuple[dict[str, str], Path],
) -> None:
    """SC-002 (review W3): the crafted lines, typed into the real console, start no shell or
    editor (every one on PATH leaves a mark) and each is refused before anything runs."""
    env, marker = pty_env
    lines = [line for line, _reason in REFUSED if "\x00" not in line and len(line) < 200]
    out = run_in_pty(env, [line.encode() + b"\r" for line in lines], wait=0.15)
    assert not marker.exists(), out
    assert out.count("Usage: rub") == 0  # nothing ran, not even help


def test_an_option_value_is_never_taken_for_the_project() -> None:
    """Codex review: ``--remote-control-name -wother`` is a name, not ``-w other``; the console's
    project is still filled in, and the record's target is that project."""
    got = parse("conv new api --remote-control-name -wother")
    assert isinstance(got, cl.Run)
    assert got.argv == ("conv", "new", "-w", "demo", "api", "--remote-control-name", "-wother")
    assert got.target == "demo"
    assert parse("down --keep-service --all").confirm is None  # type: ignore[union-attr]
    assert parse("conv --help") == cl.Run(("conv", "--help"), None, None, ("conv",))
