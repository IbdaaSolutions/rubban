"""`rub` command-line interface. Every user-facing string comes from the catalogue (D-17)."""

from __future__ import annotations

from pathlib import Path

import typer

from rubban.cli import init as _init
from rubban.cli import session as _session
from rubban.cli.common import JSON_OPTION, WORKSPACE_OPTION
from rubban.cli.member import config_app, member_app, workspace_app
from rubban.messages import msg

HELP = {"help_option_names": ["-h", "--help"]}

app = typer.Typer(
    context_settings=HELP, no_args_is_help=True, add_completion=False, help=msg("cli:help.app")
)
app.add_typer(member_app, name="member")
app.add_typer(workspace_app, name="workspace")
app.add_typer(config_app, name="config")
lead_app = typer.Typer(context_settings=HELP, no_args_is_help=True, help=msg("cli:help.lead"))
app.add_typer(lead_app, name="lead")
user_app = typer.Typer(context_settings=HELP, no_args_is_help=True, help=msg("cli:help.user"))
app.add_typer(user_app, name="user")


@app.command("init", help=msg("cli:help.init"))
def init(
    root: Path = typer.Argument(Path("."), help=msg("cli:help.arg_root")),
    name: str | None = typer.Option(None, "--name", help=msg("cli:help.option_name")),
    from_file: Path | None = typer.Option(None, "--from", help=msg("cli:help.option_from")),
    show_all: bool = typer.Option(False, "--all", help=msg("cli:help.option_all_candidates")),
) -> None:
    _init.run_init(root, name, from_file, show_all=show_all)


@app.command("up", help=msg("cli:help.up"))
def up(
    workspace: str | None = WORKSPACE_OPTION,
    no_lead: bool = typer.Option(False, "--no-lead", help=msg("cli:help.option_no_lead")),
    only: list[str] | None = typer.Option(None, "--only", help=msg("cli:help.option_only")),
) -> None:
    _session.up(workspace, no_lead, only)


@app.command("status", help=msg("cli:help.status"))
def status(
    workspace: str | None = WORKSPACE_OPTION,
    show_config: bool = typer.Option(
        False, "--show-config", help=msg("cli:help.option_show_config")
    ),
    as_json: bool = JSON_OPTION,
) -> None:
    _session.status(workspace, show_config, as_json)


@app.command("attach", help=msg("cli:help.attach"))
def attach(
    name: str = typer.Argument(..., help=msg("cli:help.arg_member")),
    workspace: str | None = WORKSPACE_OPTION,
) -> None:
    _session.attach(name, workspace)


@app.command("down", help=msg("cli:help.down"))
def down(
    workspace: str | None = WORKSPACE_OPTION,
    keep_service: bool = typer.Option(
        False, "--keep-service", help=msg("cli:help.option_keep_service")
    ),
) -> None:
    _session.down(workspace, keep_service)


@app.command("serve", help=msg("cli:help.serve"))
def serve(
    workspace: str | None = WORKSPACE_OPTION,
    detach: bool = typer.Option(False, "--detach", help=msg("cli:help.option_detach")),
) -> None:
    _session.serve(workspace, detach)


@lead_app.command("start", help=msg("cli:help.lead_start"))
def lead_start(workspace: str | None = WORKSPACE_OPTION) -> None:
    _session.lead_start(workspace)


@lead_app.command("stop", help=msg("cli:help.lead_stop"))
def lead_stop(workspace: str | None = WORKSPACE_OPTION) -> None:
    _session.lead_stop(workspace)


@user_app.command("add", help=msg("cli:help.user_add"))
def user_add(username: str) -> None:
    _session.user_add(username)


@user_app.command("passwd", help=msg("cli:help.user_passwd"))
def user_passwd(username: str) -> None:
    _session.user_passwd(username)


@user_app.command("rm", help=msg("cli:help.user_rm"))
def user_rm(username: str) -> None:
    _session.user_rm(username)


@user_app.command("revoke", help=msg("cli:help.user_revoke"))
def user_revoke(username: str) -> None:
    _session.user_revoke(username)


@user_app.command("list", help=msg("cli:help.user_list"))
def user_list(as_json: bool = JSON_OPTION) -> None:
    _session.user_list(as_json)
