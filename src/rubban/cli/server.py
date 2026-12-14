"""``rub server …`` and ``rub autostart …`` (015 contracts/cli.md).

The same settings the board's Server settings page changes, written to ``rubban.toml`` with its
comments kept. A running server picks up trust, block and access changes within seconds (it
watches the file); listening applies when it restarts.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import NoReturn, cast

import typer

from rubban import autostart
from rubban.cli.common import JSON_OPTION, Exit, fail, locations, ready_all, say
from rubban.config import models as cfg
from rubban.config import service_file
from rubban.messages import msg
from rubban.paths import Locations
from rubban.service import runner

HELP = {"help_option_names": ["-h", "--help"]}

server_app = typer.Typer(context_settings=HELP, no_args_is_help=True, help=msg("cli:help.server"))
autostart_app = typer.Typer(
    context_settings=HELP, no_args_is_help=True, help=msg("cli:help.autostart")
)
autostart_app_app = typer.Typer(
    context_settings=HELP, no_args_is_help=True, help=msg("cli:help.autostart_app")
)
autostart_app.add_typer(autostart_app_app, name="app")


def _locs() -> Locations:
    locs, _names = ready_all(locations(), skip_unreadable=True)
    return locs


def _save(locs: Locations, change: Callable[[service_file.Document], object]) -> None:
    try:
        service_file.update(locs.service_config, change)
    except cfg.ConfigError as exc:
        fail(Exit.USAGE, "cli:server.invalid", code=exc.code, config=str(locs.service_config))
    say("cli:server.saved", config=str(locs.service_config))


def _address(value: str) -> str:
    ip = cfg.canonical_ip(value)
    if ip is None:
        fail(Exit.USAGE, "cli:server.not_an_address", address=value)
    return str(ip)


@server_app.command("show", help=msg("cli:help.server_show"))
def show(as_json: bool = JSON_OPTION) -> None:
    locs = _locs()
    try:
        svc = cfg.load_service(locs.service_config)
    except cfg.ConfigError as exc:
        fail(Exit.PRECONDITION, "cli:errors.config_invalid", code=exc.code, detail=exc.detail)
    host = svc.listen.host if isinstance(svc.listen.host, str) else list(svc.listen.host)
    now = runner.listening_url(locs)
    view = {
        "listen": {"host": host, "port": svc.listen.port},
        "running_at": now,
        "trusted_proxies": list(svc.trusted_proxies),
        "access": svc.access.model_dump(mode="json"),
        "tickets": svc.tickets.model_dump(mode="json"),
    }
    if as_json:
        typer.echo(json.dumps(view, indent=2))
        return
    sep = msg("cli:server.list_separator")
    hosts = host if isinstance(host, str) else sep.join(host)
    say("cli:server.show_listen", hosts=hosts, port=svc.listen.port)
    if now:
        say("cli:server.show_running", url=now)
    else:
        say("cli:server.show_stopped")
    say("cli:server.show_trusted", items=sep.join(svc.trusted_proxies) or msg("cli:server.none"))
    say("cli:server.show_blocked", items=sep.join(svc.access.blocked) or msg("cli:server.none"))
    say("cli:server.show_access", mode=svc.access.mode,
        public_url=svc.access.public_url or msg("cli:server.none"),
        https=msg("cli:server.on" if svc.access.require_https else "cli:server.off"))  # fmt: skip
    say(
        "cli:server.show_lead_may_add",
        value=msg("cli:server.on" if svc.tickets.lead_may_add_agents else "cli:server.off"),
    )


@server_app.command("listen", help=msg("cli:help.server_listen"))
def listen(
    local: bool = typer.Option(False, "--local", help=msg("cli:help.option_server_local")),
    private: bool = typer.Option(False, "--private", help=msg("cli:help.option_server_private")),
    address: list[str] = typer.Option([], "--address", help=msg("cli:help.option_server_address")),
    port: int | None = typer.Option(None, "--port", help=msg("cli:help.option_server_port")),
) -> None:
    if sum((local, private, bool(address))) > 1:
        fail(Exit.USAGE, "cli:server.listen_one_choice")
    locs = _locs()
    try:
        current = cfg.load_service(locs.service_config).listen
    except cfg.ConfigError as exc:
        fail(Exit.PRECONDITION, "cli:errors.config_invalid", code=exc.code, detail=exc.detail)
    host: str | list[str] = (
        "127.0.0.1" if local else cfg.PRIVATE if private
        else [_address(a) for a in address] if address
        else current.host if isinstance(current.host, str) else list(current.host)
    )  # fmt: skip
    _save(locs, lambda doc: service_file.set_listen(doc, host, port or current.port))
    say("cli:server.applies_at_restart")


def _list_edit(key: str, value: str, *, add: bool, section: str | None = None) -> None:
    locs = _locs()
    _save(locs, lambda doc: service_file.edit_list(doc, key, value, add=add, section=section))


@server_app.command("trust", help=msg("cli:help.server_trust"))
def trust(address: str = typer.Argument(..., help=msg("cli:help.arg_server_address"))) -> None:
    _list_edit("trusted_proxies", address.strip(), add=True)


@server_app.command("untrust", help=msg("cli:help.server_untrust"))
def untrust(address: str = typer.Argument(..., help=msg("cli:help.arg_server_address"))) -> None:
    matches = service_file.removal_matches(address.strip(), ranges=True)
    _save(_locs(), lambda doc: service_file.remove_matching(
        doc, "trusted_proxies", matches, missing_ok=True))  # fmt: skip


@server_app.command("block", help=msg("cli:help.server_block"))
def block(address: str = typer.Argument(..., help=msg("cli:help.arg_server_address"))) -> None:
    _list_edit("blocked", _address(address), add=True, section="access")


@server_app.command("unblock", help=msg("cli:help.server_unblock"))
def unblock(address: str = typer.Argument(..., help=msg("cli:help.arg_server_address"))) -> None:
    matches = service_file.removal_matches(_address(address), ranges=False)
    _save(_locs(), lambda doc: service_file.remove_matching(
        doc, "blocked", matches, section="access", missing_ok=True))  # fmt: skip


@server_app.command("public-url", help=msg("cli:help.server_public_url"))
def public_url(
    url: str = typer.Argument("", help=msg("cli:help.arg_server_url")),
    clear: bool = typer.Option(False, "--clear", help=msg("cli:help.option_server_clear")),
) -> None:
    if bool(url) == clear:
        fail(Exit.USAGE, "cli:server.url_or_clear")
    locs = _locs()
    _save(locs, lambda doc: service_file.set_access(doc, public_url="" if clear else url))


@server_app.command("require-https", help=msg("cli:help.server_require_https"))
def require_https(value: str = typer.Argument(..., metavar="on|off")) -> None:
    if value not in ("on", "off"):
        fail(Exit.USAGE, "cli:server.on_or_off")
    locs = _locs()
    _save(locs, lambda doc: service_file.set_access(doc, require_https=value == "on"))


@server_app.command("lead-may-add-agents", help=msg("cli:help.server_lead_may_add_agents"))
def lead_may_add_agents(value: str = typer.Argument(..., metavar="on|off")) -> None:
    """The default for every project that does not set its own (a project's or a
    conversation's own setting wins)."""
    if value not in ("on", "off"):
        fail(Exit.USAGE, "cli:server.on_or_off")
    locs = _locs()
    _save(locs, lambda doc: service_file.set_tickets(doc, value == "on"))


@server_app.command("access", help=msg("cli:help.server_access"))
def access(value: str = typer.Argument(..., metavar="any|proxy-only")) -> None:
    modes = {"any": cfg.ACCESS_ANY, "proxy-only": cfg.ACCESS_PROXY_ONLY}
    if value not in modes:
        fail(Exit.USAGE, "cli:server.any_or_proxy_only")
    locs = _locs()
    _save(locs, lambda doc: service_file.set_access(doc, mode=modes[value]))


def _restart(locs: Locations) -> None:
    try:
        pid = autostart.restart(locs)
    except autostart.StillRunningError:
        fail(Exit.CONFLICT, "cli:server.not_stopped")
    if pid is None:
        fail(Exit.CONFLICT, "cli:server.not_started", log=str(locs.state / "service.log"))
    say("cli:server.restarted", url=runner.service_url(locs) or "")


@server_app.command("restart", help=msg("cli:help.server_restart"))
def restart() -> None:
    _restart(_locs())


@server_app.command("reset-network", help=msg("cli:help.server_reset_network"))
def reset_network() -> None:
    locs = _locs()
    _save(locs, service_file.reset_network)
    _restart(locs)  # also starts one that had stopped because it could not listen (FR-034)


# --- rub autostart -------------------------------------------------------------------------------


def _not_ours(exc: autostart.NotOursError) -> NoReturn:
    fail(Exit.CONFLICT, "cli:autostart.not_ours", file=str(exc))


@autostart_app.command("status", help=msg("cli:help.autostart_status"))
def autostart_status(as_json: bool = JSON_OPTION) -> None:
    locs = _locs()
    st = autostart.status(locs)
    if as_json:
        typer.echo(json.dumps(st, indent=2))
        return
    server = cast(dict[str, object], st["server"])
    if not server["registered"]:
        say("cli:autostart.server_off")
    elif not server["command_exists"]:
        say("cli:autostart.server_stale", file=str(server["file"]))
    elif not server["ours"]:
        say("cli:autostart.server_elsewhere", file=str(server["file"]))
    else:
        say("cli:autostart.server_on", file=str(server["file"]))
    if server["failed"]:
        say("cli:autostart.failed_too_often")
    say("cli:autostart.running" if server["running"] else "cli:autostart.not_running")


@autostart_app.command("on", help=msg("cli:help.autostart_on"))
def autostart_on(
    yes: bool = typer.Option(False, "--yes", help=msg("cli:help.option_autostart_yes")),
) -> None:
    locs = _locs()
    reg = autostart.server_registration(locs)
    say("cli:autostart.will_write", file=str(reg.file))
    say("cli:autostart.will_run", command=" ".join(reg.command))
    if not yes and (not sys.stdin.isatty() or not typer.confirm(msg("cli:autostart.confirm"))):
        fail(Exit.USAGE, "cli:autostart.not_confirmed")
    try:
        autostart.enable_server(locs)
    except autostart.NotOursError as exc:
        _not_ours(exc)
    except autostart.StillRunningError:
        fail(Exit.CONFLICT, "cli:autostart.still_running")
    except autostart.JobError:
        fail(Exit.CONFLICT, "cli:server.not_started", log=str(locs.state / "service.log"))
    if runner.running_pid(locs) is None:
        fail(Exit.CONFLICT, "cli:server.not_started", log=str(locs.state / "service.log"))
    say("cli:autostart.turned_on", url=runner.service_url(locs) or "")


@autostart_app.command("off", help=msg("cli:help.autostart_off"))
def autostart_off() -> None:
    removed = False
    try:
        removed = autostart.disable_server()
    except autostart.NotOursError as exc:
        _not_ours(exc)
    say("cli:autostart.turned_off" if removed else "cli:autostart.server_off")


@autostart_app_app.command("on", help=msg("cli:help.autostart_app_on"))
def autostart_app_on() -> None:
    done = False
    try:
        done = autostart.enable_app()
    except autostart.NotOursError as exc:
        _not_ours(exc)
    if not done:
        fail(Exit.PRECONDITION, "cli:autostart.no_app")
    say("cli:autostart.app_on")


@autostart_app_app.command("off", help=msg("cli:help.autostart_app_off"))
def autostart_app_off() -> None:
    try:
        autostart.disable_app()
    except autostart.NotOursError as exc:
        _not_ours(exc)
    say("cli:autostart.app_off")
