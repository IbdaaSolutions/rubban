//! `rub server …` and `rub autostart …` (cli/server.py, 015 contracts/cli.md).
//!
//! The same settings the board's Server settings page changes, written to `rubban.toml` with its
//! comments kept. A running server picks up trust, block and access changes within seconds;
//! listening applies when it restarts.

use rubban_core::autostart::{self, AutostartError};
use rubban_core::config::models::{self as cfg, ConfigError, Hosts};
use rubban_core::config::service_file::{self, Document};
use rubban_core::paths::Locations;
use rubban_service::runner::{self, Runner};
use serde_json::json;

use crate::common::{Exit, config_failed, confirm, dumps_indent, echo, locations, ready_all, stdin_is_tty};
use crate::tree::*;
use crate::{fail, m, say};

fn locs() -> Locations {
    ready_all(&locations(&[]), true, false, true).0
}

fn save(locs: &Locations, change: impl FnOnce(&mut Document) -> Result<(), ConfigError>) {
    let path = locs.service_config();
    if let Err(e) = service_file::update(&path, |doc| change(doc).map_err(anyhow::Error::from), None) {
        match e.downcast_ref::<ConfigError>() {
            Some(c) => fail!(Exit::Usage, "cli:server.invalid", code = &c.code, config = path.as_path()),
            None => crate::common::fail_text(Exit::Failure, &e.to_string()),
        }
    }
    say!("cli:server.saved", config = path.as_path());
}

fn address(value: &str) -> String {
    match cfg::canonical_ip(value) {
        Some(ip) => ip.to_string(),
        None => fail!(Exit::Usage, "cli:server.not_an_address", address = value),
    }
}

fn load_service(locs: &Locations) -> cfg::Service {
    cfg::load_service(&locs.service_config()).unwrap_or_else(|e| config_failed(Exit::Precondition, &e))
}

pub fn run(cmd: ServerCmd) {
    match cmd {
        ServerCmd::Show(a) => show(a.as_json),
        ServerCmd::Listen(a) => listen(a),
        ServerCmd::Trust(a) => {
            let value = a.address.trim().to_string();
            save(&locs(), |doc| service_file::edit_list(doc, "trusted_proxies", &value, true, None));
        }
        ServerCmd::Untrust(a) => {
            let matches = service_file::removal_matches(a.address.trim(), true);
            save(&locs(), |doc| service_file::remove_matching(doc, "trusted_proxies", matches, None, true).map(|_| ()));
        }
        ServerCmd::Block(a) => {
            let value = address(&a.address);
            save(&locs(), |doc| service_file::edit_list(doc, "blocked", &value, true, Some("access")));
        }
        ServerCmd::Unblock(a) => {
            let matches = service_file::removal_matches(&address(&a.address), false);
            save(&locs(), |doc| service_file::remove_matching(doc, "blocked", matches, Some("access"), true).map(|_| ()));
        }
        ServerCmd::PublicUrl(a) => {
            let url = a.url;
            if !url.is_empty() == a.clear {
                fail!(Exit::Usage, "cli:server.url_or_clear");
            }
            let value = if a.clear { String::new() } else { url };
            save(&locs(), |doc| service_file::set_access(doc, vec![("public_url", value.as_str().into())]));
        }
        ServerCmd::RequireHttps(a) => {
            if a.value != "on" && a.value != "off" {
                fail!(Exit::Usage, "cli:server.on_or_off");
            }
            let on = a.value == "on";
            save(&locs(), |doc| service_file::set_access(doc, vec![("require_https", on.into())]));
        }
        ServerCmd::LeadMayAddAgents(a) => {
            // the default for every project that does not set its own
            if a.value != "on" && a.value != "off" {
                fail!(Exit::Usage, "cli:server.on_or_off");
            }
            let on = a.value == "on";
            save(&locs(), |doc| service_file::set_tickets(doc, on));
        }
        ServerCmd::Access(a) => {
            let mode = match a.value.as_str() {
                "any" => cfg::ACCESS_ANY,
                "proxy-only" => cfg::ACCESS_PROXY_ONLY,
                _ => fail!(Exit::Usage, "cli:server.any_or_proxy_only"),
            };
            save(&locs(), |doc| service_file::set_access(doc, vec![("mode", mode.into())]));
        }
        ServerCmd::Restart(_) => restart(&locs()),
        ServerCmd::ResetNetwork(_) => {
            let l = locs();
            save(&l, service_file::reset_network);
            restart(&l); // also starts one that had stopped because it could not listen
        }
    }
}

fn show(as_json: bool) {
    let l = locs();
    let svc = load_service(&l);
    let host = match &svc.listen.host {
        Hosts::One(h) => json!(h),
        Hosts::Many(hs) => json!(hs),
    };
    let now = runner::listening_url(&l);
    if as_json {
        let view = json!({
            "listen": {"host": host, "port": svc.listen.port},
            "running_at": now,
            "trusted_proxies": svc.trusted_proxies,
            "access": serde_json::to_value(&svc.access).unwrap_or_default(),
            "tickets": serde_json::to_value(&svc.tickets).unwrap_or_default(),
        });
        echo(&dumps_indent(&view, true));
        return;
    }
    let sep = m!("cli:server.list_separator");
    let hosts = match &svc.listen.host {
        Hosts::One(h) => h.clone(),
        Hosts::Many(hs) => hs.join(&sep),
    };
    let none = || m!("cli:server.none");
    say!("cli:server.show_listen", hosts = hosts, port = svc.listen.port);
    match now {
        Some(url) => say!("cli:server.show_running", url = url),
        None => say!("cli:server.show_stopped"),
    }
    let or_none = |items: &[String]| if items.is_empty() { none() } else { items.join(&sep) };
    say!("cli:server.show_trusted", items = or_none(&svc.trusted_proxies));
    say!("cli:server.show_blocked", items = or_none(&svc.access.blocked));
    let public = if svc.access.public_url.is_empty() { none() } else { svc.access.public_url.clone() };
    let https = m!(if svc.access.require_https { "cli:server.on" } else { "cli:server.off" });
    say!("cli:server.show_access", mode = &svc.access.mode, public_url = public, https = https);
    let lead_add = m!(if svc.tickets.lead_may_add_agents { "cli:server.on" } else { "cli:server.off" });
    say!("cli:server.show_lead_may_add", value = lead_add);
}

fn listen(a: ServerListen) {
    if [a.local, a.private, !a.address.is_empty()].iter().filter(|x| **x).count() > 1 {
        fail!(Exit::Usage, "cli:server.listen_one_choice");
    }
    let l = locs();
    let current = load_service(&l).listen;
    let host = if a.local {
        Hosts::One("127.0.0.1".into())
    } else if a.private {
        Hosts::One(cfg::PRIVATE.into())
    } else if !a.address.is_empty() {
        Hosts::Many(a.address.iter().map(|x| address(x)).collect())
    } else {
        current.host.clone()
    };
    let port = a.port.filter(|p| *p != 0).unwrap_or(current.port);
    save(&l, |doc| service_file::set_listen(doc, &host, port));
    say!("cli:server.applies_at_restart");
}

fn restart(l: &Locations) {
    let log = l.state.join("service.log");
    match autostart::restart(l, &Runner) {
        Err(AutostartError::StillRunning) => fail!(Exit::Conflict, "cli:server.not_stopped"),
        Ok(None) | Err(_) => fail!(Exit::Conflict, "cli:server.not_started", log = log.as_path()),
        Ok(Some(_)) => say!("cli:server.restarted", url = runner::service_url(l).unwrap_or_default()),
    }
}

// --- rub autostart ------------------------------------------------------------------------------

fn not_ours(file: &str) -> ! {
    fail!(Exit::Conflict, "cli:autostart.not_ours", file = file)
}

pub fn run_autostart(cmd: AutostartCmd) {
    match cmd {
        AutostartCmd::Status(a) => autostart_status(a.as_json),
        AutostartCmd::On(a) => autostart_on(a.yes),
        AutostartCmd::Off(_) => {
            let removed = match autostart::disable_server() {
                Ok(r) => r,
                Err(AutostartError::NotOurs(f)) => not_ours(&f),
                Err(_) => false,
            };
            say!(if removed { "cli:autostart.turned_off" } else { "cli:autostart.server_off" });
        }
        AutostartCmd::App(app) => match app.cmd {
            AutostartAppCmd::On(_) => {
                match autostart::enable_app() {
                    Ok(true) => {}
                    Err(AutostartError::NotOurs(f)) => not_ours(&f),
                    _ => fail!(Exit::Precondition, "cli:autostart.no_app"),
                }
                say!("cli:autostart.app_on");
            }
            AutostartAppCmd::Off(_) => {
                if let Err(AutostartError::NotOurs(f)) = autostart::disable_app() {
                    not_ours(&f);
                }
                say!("cli:autostart.app_off");
            }
        },
    }
}

fn autostart_status(as_json: bool) {
    let l = locs();
    let st = autostart::status(&l, &Runner);
    if as_json {
        echo(&dumps_indent(&st, true));
        return;
    }
    let server = &st["server"];
    let file = server["file"].as_str().unwrap_or_default();
    let yes = |k: &str| server[k].as_bool().unwrap_or(false);
    if !yes("registered") {
        say!("cli:autostart.server_off");
    } else if !yes("command_exists") {
        say!("cli:autostart.server_stale", file = file);
    } else if !yes("ours") {
        say!("cli:autostart.server_elsewhere", file = file);
    } else {
        say!("cli:autostart.server_on", file = file);
    }
    if server["failed"].as_bool().unwrap_or(false) || server["failed"].is_string() {
        say!("cli:autostart.failed_too_often");
    }
    say!(if yes("running") { "cli:autostart.running" } else { "cli:autostart.not_running" });
}

fn autostart_on(yes: bool) {
    let l = locs();
    let reg = autostart::server_registration(&l);
    say!("cli:autostart.will_write", file = reg.file.as_path());
    say!("cli:autostart.will_run", command = reg.command.join(" "));
    if !yes && (!stdin_is_tty() || !confirm(&m!("cli:autostart.confirm"), false)) {
        fail!(Exit::Usage, "cli:autostart.not_confirmed");
    }
    let log = l.state.join("service.log");
    match autostart::enable_server(&l, &Runner) {
        Ok(()) => {}
        Err(AutostartError::NotOurs(f)) => not_ours(&f),
        Err(AutostartError::StillRunning) => fail!(Exit::Conflict, "cli:autostart.still_running"),
        Err(_) => fail!(Exit::Conflict, "cli:server.not_started", log = log.as_path()),
    }
    if runner::running_pid(&l).is_none() {
        fail!(Exit::Conflict, "cli:server.not_started", log = log.as_path());
    }
    say!("cli:autostart.turned_on", url = runner::service_url(&l).unwrap_or_default());
}
