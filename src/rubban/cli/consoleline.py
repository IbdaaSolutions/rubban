"""The rub console's line rules (009 FR-002, FR-005, FR-007; research C6, C7). Pure: no I/O.

A line becomes an argument list for ``rub`` or is refused before anything runs. The console is not
a shell, so everything a shell would treat specially outside quotes (operators, substitution,
globs, a leading ``~``, comments, environment assignments) is refused rather than passed on as
text the owner may have meant for a shell. Quotes and backslash escapes work as in a shell, so
any text, Arabic included, reaches ``rub`` exactly as typed.
"""

from __future__ import annotations

import re
import shlex
import unicodedata
from dataclasses import dataclass
from typing import Any, Protocol

MAX_LINE = 4096
BUILTINS = frozenset({"help", "use", "exit", "clear"})
# Commands the console never runs, by resolved command path (FR-007): attaching would put the
# console's terminal inside a session; serving would start a second service; a console inside a
# console has no use.
REFUSED: dict[tuple[str, ...], str] = {
    ("attach",): "attach",
    ("conv", "attach"): "attach",
    ("serve",): "serve",
}
# Refused only as exactly this path: ``console log`` runs, the prompt itself does not.
REFUSED_EXACT: dict[tuple[str, ...], str] = {("console",): "nested_console"}
OPERATORS = frozenset("|;&<>()")
GLOBS = frozenset("*?[")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


class Command(Protocol):
    """A command of the CLI tree Typer builds (its own Click), read by shape: a group has
    ``commands``; every command has ``params``."""

    params: list[Any]


def subcommands(cmd: Command) -> dict[str, Command]:
    found: object = getattr(cmd, "commands", None)
    return found if isinstance(found, dict) else {}  # pyright: ignore[reportUnknownVariableType]


@dataclass(frozen=True)
class Empty:
    pass


@dataclass(frozen=True)
class Builtin:
    name: str
    args: tuple[str, ...]


@dataclass(frozen=True)
class Run:
    argv: tuple[str, ...]  # what follows ``rub``
    target: str | None  # the project the command runs for, when it takes one
    confirm: str | None  # "down": ask first, it stops the service hosting the console
    path: tuple[str, ...]  # the resolved command path, e.g. ("conv", "rename")


@dataclass(frozen=True)
class Refused:
    reason: str
    command: str | None  # the first word, only when it is a rub command name
    # ``unknown_command``: the group typed, the word that is none of its commands, and its
    # commands, so the refusal can name them.
    params: tuple[tuple[str, str], ...] = ()


Parsed = Empty | Builtin | Run | Refused


def scan(line: str) -> str | None:
    """Why ``line`` cannot run, before it is split; None when it may."""
    if len(line) > MAX_LINE:
        return "too_long"
    if any(c != "\t" and unicodedata.category(c) == "Cc" for c in line):
        return "control"
    quote: str | None = None
    escaped = False
    word_start = True
    for i, c in enumerate(line):
        if escaped:
            escaped, word_start = False, False
            continue
        if quote == "'":
            if c == "'":
                quote = None
            continue
        if quote == '"':
            # As the split below (shlex): a backslash escapes only a quote or a backslash here,
            # so "\\$x" is still a substitution to a shell and refused.
            if c == "\\" and line[i + 1 : i + 2] in ('"', "\\"):
                escaped = True
            elif c == '"':
                quote = None
            elif c in "$`":
                return "substitution"  # a shell expands these inside double quotes too
            continue
        if c == "\\":
            escaped = True
            continue
        if c in "'\"":
            quote, word_start = c, False
            continue
        if c in " \t":
            word_start = True
            continue
        if c in "$`":
            return "substitution"
        if c in OPERATORS:
            return "operator"
        if c in GLOBS:
            return "glob"
        if word_start and c == "~":
            return "tilde"
        if word_start and c == "#":
            return "comment"
        word_start = False
    if quote is not None or escaped:
        return "quotes"
    first = line.split(None, 1)[0] if line.strip() else ""
    if ASSIGNMENT.match(first):
        return "assignment"
    return None


def resolve(root: Command, words: list[str]) -> tuple[tuple[str, ...], Command]:
    """The longest command path that ``words`` start with, and that command."""
    cur, path = root, list[str]()
    for w in words:
        nxt = subcommands(cur).get(w)
        if nxt is None:
            break
        cur = nxt
        path.append(w)
    return tuple(path), cur


def given(cmd: Command, name: str, args: list[str]) -> dict[str, Any]:
    """What the command itself would make of ``args`` (its own parser, without running anything:
    Click's resilient parsing invokes no callback), so an option's value is never mistaken for an
    option (Codex review, 2026-10-22). Empty when the arguments do not parse."""
    make = getattr(cmd, "make_context", None)
    if make is None:
        return {}
    try:
        return dict(make(name, list(args), resilient_parsing=True).params)
    except Exception:  # an unparsable line is rub's to reject when it runs
        return {}


def all_projects(cmd: Command, params: dict[str, Any]) -> bool:
    """``--all`` (or ``--board``, 012: the board alone, no project) given to a command that
    declares it: no project is meant, so none is filled in."""
    return any(
        ("--all" in getattr(p, "opts", ()) or "--board" in getattr(p, "opts", ()))
        and params.get(getattr(p, "name", "")) is True
        for p in cmd.params
    )


def takes_workspace(cmd: Command) -> bool:
    return any(
        getattr(p, "param_type_name", "") == "option" and "--workspace" in getattr(p, "opts", ())
        for p in cmd.params
    )


def help_path(root: Command, args: tuple[str, ...]) -> tuple[str, ...] | None:
    """``help``'s words as a command path, or None when any word is not a command name."""
    path, _cmd = resolve(root, list(args))
    return path if len(path) == len(args) else None


def asks_help(root: Command, line: str) -> tuple[str, ...] | None:
    """``ticket help``, ``ticket ?`` or ``?``: help for that command path, as ``help ticket``
    gives it. Only when every word before is a command name, so ``conv rename x help`` stays a
    title."""
    words = line.split()
    if not words or words[-1] not in ("help", "?"):
        return None
    if words == ["help"]:
        return None  # the builtin itself
    return help_path(root, tuple(words[:-1]))


def parse(line: str, project: str | None, root: Command) -> Parsed:
    commands = subcommands(root)
    if (asked := asks_help(root, line)) is not None:
        return Builtin("help", asked)
    lead = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9_-]*)", line)
    command = lead.group(1) if lead and lead.group(1) in commands else None
    why = scan(line)
    if why is not None:
        return Refused(why, command)
    words = shlex.split(line, posix=True)
    if not words:
        return Empty()
    first = words[0]
    if first in BUILTINS:
        args = tuple(words[1:])
        if first == "help" and help_path(root, args) is None:
            return Refused("help_args", None)
        return Builtin(first, args)
    if first not in commands:
        return Refused("not_rub", None)
    path, cmd = resolve(root, words)
    for refused, reason in REFUSED.items():
        if path[: len(refused)] == refused:
            return Refused(reason, first)
    rest = words[len(path) :]
    if path in REFUSED_EXACT and rest[:1] not in (["-h"], ["--help"]):
        return Refused(REFUSED_EXACT[path], first)
    # A group takes no options or arguments of its own here: anything after it but help would
    # let Click pick the sub-command past the checks above (``conv -- attach``, Codex review).
    if subcommands(cmd) and rest and rest[0] not in ("-h", "--help"):
        if not rest[0].startswith("-"):  # a word that is none of the group's commands
            names = ", ".join(
                n for n, c in subcommands(cmd).items() if not getattr(c, "hidden", False)
            )
            group = " ".join(path)
            return Refused("unknown_command", first,
                           (("group", group), ("word", rest[0]), ("names", names)))  # fmt: skip
        return Refused("group_args", first)
    params = given(cmd, path[-1], rest)
    named = params.get("workspace")
    target: str | None = named if isinstance(named, str) and named else None
    if (
        target is None and project is not None and takes_workspace(cmd)
        and not all_projects(cmd, params)
    ):  # fmt: skip
        rest = ["-w", project, *rest]
        target = project
    confirm = "down" if path == ("down",) and stops_board(params) else None
    return Run(tuple([*path, *rest]), target, confirm, path)


def stops_board(params: dict[str, Any]) -> bool:
    """Whether a ``down`` stops the board, and the console it hosts (012 FR-003): only
    ``--board``, and ``--all`` without ``--keep-service``. ``down`` alone stops nothing and
    ``down -w <p>`` keeps the board."""
    if params.get("board") is True:
        return True
    return params.get("all_projects") is True and params.get("keep_service") is not True
