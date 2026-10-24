"""``rub init`` and the member checklist it shares with ``rub member`` (FR-001 to FR-007).

Writes only ``<config>/workspaces/<name>.toml`` — never anything under the root or a member.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import typer

from rubban import paths
from rubban.cli import picker
from rubban.cli.common import (
    Exit,
    fail,
    locations,
    save,
    say,
    warn,
    with_overlaps,
    workspace_file,
)
from rubban.config import models as cfg
from rubban.discovery import candidates as disc
from rubban.discovery import inheritance as inh
from rubban.messages import msg
from rubban.service import manage

# Has Claude Code ever run in a folder? (only its project folder's existence; discovery owns it)
opened_before = disc.seen_before


def _parse_numbers(raw: str, upper: int) -> list[int] | None:
    raw = raw.strip()
    if not raw:
        return []
    out: list[int] = []
    for part in re.split(r"[,\s]+", raw):
        if not part.isdigit() or not 1 <= int(part) <= upper:
            return None
        out.append(int(part) - 1)
    return sorted(set(out))


def _ask_numbers(key: str, upper: int) -> list[int]:
    while True:
        picked = _parse_numbers(typer.prompt(msg(key), default="", show_default=False), upper)
        if picked is not None:
            return picked
        warn("cli:init.bad_numbers", max=upper)


def _origin(s: inh.Source) -> str:
    if s.origin == "user":
        return msg("cli:init.inherit.origin_user")
    return msg("cli:init.inherit.origin_parent", path=s.origin.removeprefix("parent:"))


def inheritance_checklist(member_path: Path) -> tuple[Path, ...]:
    """Show every inherited source; nothing ticked by default (FR-007). Returns kept paths."""
    sources = inh.scan(member_path)
    excludable = [s for s in sources if s.excludable]
    if not sources:
        say("cli:init.inherit.none")
        return ()
    say("cli:init.inherit.header", path=member_path)
    ticking = bool(excludable) and picker.interactive()
    if not ticking:
        for i, s in enumerate(excludable, 1):
            say(
                "cli:init.inherit.item",
                n=i,
                kind=msg(f"cli:kinds.{s.kind}"),
                path=s.path,
                origin=_origin(s),
            )
            for e in s.effects:
                warn(f"cli:init.inherit.effect.{e}")
    for s in sources:
        if not s.excludable:
            why = inh.why_fixed(s)
            say(
                "cli:init.inherit.fixed",
                kind=msg(f"cli:kinds.{s.kind}"),
                path=s.path,
                origin=_origin(s),
                why=msg(f"cli:init.inherit.why.{why}"),
            )
    if not excludable:
        return ()
    if ticking:
        say("cli:init.inherit.tick")
        labels = [
            "\n".join(
                [
                    msg(
                        "cli:init.inherit.tick_item",
                        kind=msg(f"cli:kinds.{s.kind}"),
                        path=s.path,
                        origin=_origin(s),
                    )
                ]
                + [msg(f"cli:init.inherit.effect.{e}") for e in s.effects]
            )
            for s in excludable
        ]
        keep = picker.tick(labels, msg("cli:init.tick_hint"))
    else:
        keep = _ask_numbers("cli:init.inherit.ask", len(excludable))
    return tuple(excludable[i].path for i in keep)


def ask_member(c_path: Path, suggested: str, taken: set[str]) -> cfg.Member:
    name = suggested
    while True:
        name = typer.prompt(msg("cli:init.member.name", path=c_path), default=name)
        if re.fullmatch(cfg.SLUG[1:-1], name) and name not in taken | cfg.RESERVED_MEMBER_NAMES:
            break
        warn("cli:init.member.bad_name")
    role = ask_role("")
    model = typer.prompt(msg("cli:init.member.model"), default="", show_default=False) or None
    commands = ask_commands()
    if not opened_before(c_path):
        warn("cli:init.member.never_opened", path=c_path)
    inherit = inheritance_checklist(c_path)
    return cfg.Member(
        name=name,
        path=c_path,
        role=role,
        model=model,
        start_commands=tuple(commands),
        inherit=inherit,
        detected=disc.signals_for(c_path),
    )


def ask_role(default: str) -> str:
    while True:
        role = typer.prompt(
            msg("cli:init.member.role"), default=default, show_default=bool(default)
        )
        if len(role) <= cfg.ROLE_MAX:
            return role
        warn("cli:init.member.role_too_long", max=cfg.ROLE_MAX)


def ask_commands() -> list[cfg.StartCommand]:
    commands: list[cfg.StartCommand] = []
    while typer.confirm(msg("cli:init.member.add_command"), default=False):
        cmd_name = typer.prompt(msg("cli:init.member.command_name"))
        if cmd_name == "claude" or cmd_name in {c.name for c in commands}:
            warn("cli:init.member.bad_command_name")
            continue
        cmd = typer.prompt(msg("cli:init.member.command"))
        try:
            commands.append(cfg.StartCommand(name=cmd_name, command=cmd))
        except ValueError as exc:
            bypass = "start_command_bypass" in str(exc)
            warn("cli:init.member.command_bypass" if bypass else "cli:init.member.bad_command_name")
    return commands


def with_lead_folder(
    locs: paths.Locations, ws: cfg.Workspace, folder: Path, yes: bool
) -> cfg.Workspace:
    """``rub init --lead-folder`` (FR-035 to FR-038): the folder must exist and be readable and
    never be one of Rubban's; its inherited files are offered as a member's are (nothing kept by
    default, FR-036a); overlaps with agents are told and confirmed as the board does."""
    chosen = folder.expanduser().absolute().resolve()
    if not chosen.is_dir() or not os.access(chosen, os.R_OK | os.X_OK):
        fail(Exit.PRECONDITION, "cli:manage.lead_folder_missing", path=chosen)
    if cfg.lead_folder_is_rubbans(locs, chosen):
        fail(Exit.PRECONDITION, "cli:manage.lead_folder_rubban")
    say("cli:init.lead_folder", path=chosen)
    kept = inheritance_checklist(chosen)
    lead = ws.lead.model_copy(update={"folder": chosen, "inherit": kept,
                                      "detected": disc.signals_for(chosen)})  # fmt: skip
    planned = ws.model_copy(update={"lead": lead})
    return with_overlaps(lambda c: manage.confirm_overlaps(locs, planned, c), yes)


def run_init(
    root: Path,
    name: str | None,
    from_file: Path | None,
    *,
    show_all: bool = False,
    lead_folder: Path | None = None,
    yes: bool = False,
) -> None:
    if from_file is not None:
        try:
            ws = cfg.load_workspace(from_file)
        except cfg.ConfigError as exc:
            fail(Exit.USAGE, "cli:errors.config_invalid", code=exc.code, detail=exc.detail)
        # The file names its own root and members: those are what Rubban must stay out of,
        # wherever the command is run from (akhiq T090 cycle 5).
        locs = locations(protected=ws.protected_roots())
        if workspace_file(locs, ws.name).exists():
            fail(Exit.CONFLICT, "cli:init.exists", name=ws.name)
        if lead_folder is not None:
            ws = with_lead_folder(locs, ws, lead_folder, yes)
        target = save(locs, ws)
        say("cli:init.saved", path=target)
        return

    locs = locations(protected=[root.resolve()])
    root = root.resolve()
    if not root.is_dir():
        fail(Exit.PRECONDITION, "cli:errors.path_missing", path=root)
    ws_name = name or disc.slugify(root.name)
    if workspace_file(locs, ws_name).exists():
        fail(Exit.CONFLICT, "cli:init.exists", name=ws_name)

    everything = disc.discover(root)
    if not everything:
        fail(Exit.PRECONDITION, "cli:init.no_candidates", root=root)
    found = [c for c in everything if show_all or c.inside is None]
    say("cli:init.candidates_header", root=root)
    shown: list[tuple[str, str]] = []
    for c in found:
        rel = c.path.relative_to(root).as_posix() if c.path != root else "."
        shown.append((rel, ", ".join(msg(f"cli:signals.{s}") for s in c.signals)))
    ticking = picker.interactive()
    if not ticking:
        for i, (rel, signals) in enumerate(shown, 1):
            say("cli:init.candidate", n=i, path=rel, signals=signals)
    folded = len(everything) - len(found)
    if folded:
        say("cli:init.folded", count=folded)
    if ticking:
        say("cli:init.pick_tick")
        labels = [msg("cli:init.candidate_tick", path=r, signals=sg) for r, sg in shown]
        picked = picker.tick(labels, msg("cli:init.tick_hint"))
    else:
        picked = _ask_numbers("cli:init.pick", len(found))

    members: list[cfg.Member] = []
    for i in picked:
        c = found[i]
        if c.path == root:
            warn("cli:init.root_lazy_loading")
        members.append(ask_member(c.path, c.name, {m.name for m in members}))
    while typer.confirm(msg("cli:init.add_outside"), default=False):
        extra = Path(typer.prompt(msg("cli:init.outside_path"))).expanduser().resolve()
        if not extra.is_dir():
            warn("cli:errors.path_missing", path=extra)
            continue
        suggested = disc.unique_names([disc.slugify(extra.name)], {m.name for m in members})[0]
        members.append(ask_member(extra, suggested, {m.name for m in members}))
    if not members:
        fail(Exit.USAGE, "cli:init.nothing_picked")

    ws = cfg.Workspace(name=ws_name, root=root, members=tuple(members))
    if lead_folder is not None:
        ws = with_lead_folder(locs, ws, lead_folder, yes)
    target = save(locs, ws)
    say("cli:init.saved", path=target)


def export_config(name: str | None, to: Path | None, yes: bool) -> None:
    """Opt-in copy of the workspace TOML (FR-006). Never edits ignore files."""
    from rubban.cli.common import load_workspace

    locs = locations()
    ws = load_workspace(locs, name)
    target = (to or ws.root / "rubban.workspace.toml").expanduser().resolve()
    say("cli:export.target", path=target)
    if not yes and not typer.confirm(msg("cli:export.confirm"), default=False):
        fail(Exit.USAGE, "cli:export.cancelled")
    if (
        target.exists()
        and not yes
        and not typer.confirm(msg("cli:export.overwrite"), default=False)
    ):
        fail(Exit.USAGE, "cli:export.cancelled")
    if target.is_symlink():
        fail(Exit.PRECONDITION, "cli:export.symlink", path=target)
    shutil.copyfile(workspace_file(locs, ws.name), target, follow_symlinks=False)
    say("cli:export.done", path=target)
    warn("cli:export.keep_out_of_vcs")
