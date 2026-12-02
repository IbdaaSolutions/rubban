//! owner: service-core agent
//!
//! The Rubban service process: hook ingest, liveness reconciliation and the board. The same
//! files as Python's `service/runner.py` (`<state>/service.pid`, `service.addresses`,
//! `service.lock`, `service.log`), so `rub` from either implementation sees the other's service.

use std::io::Write;
use std::net::{IpAddr, SocketAddr, TcpListener, ToSocketAddrs};
use std::os::fd::{FromRawFd, IntoRawFd, RawFd};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};

use rubban_core::autostart;
use rubban_core::config::models::{self as cfg, Hosts, Listen};
use rubban_core::launch::tmux;
use rubban_core::paths::{self, Locations};
use rubban_core::store::{db, repo};
use serde_json::{Value, json};
use tokio::sync::Notify;

use crate::app::{self, Board, deps};
use crate::reconcile::{self, Reconciler};
use crate::{ingest, live, server_routes};

pub const RECONCILE_EVERY: Duration = Duration::from_secs(2);
pub const BROADCAST_EVERY: Duration = Duration::from_secs(10);
pub const CONSOLE_EVERY: Duration = Duration::from_secs(1);
pub const PRUNE_EVERY: Duration = Duration::from_secs(24 * 3600);
pub const AUTO_CLOSE_EVERY: Duration = Duration::from_secs(15 * 60);
/// How long the web listeners get to finish what they are answering (Python: `wait_for(web, 5)`).
pub const WEB_DRAIN: Duration = Duration::from_secs(5);
/// How long a signalled stop may take before the watchdog ends the process: longer than the web
/// drain plus ending the consoles and terminals, so an ordinary slow stop finishes by itself.
pub const STOP_GRACE: Duration = Duration::from_secs(10);
/// How long the watchdog's own tidying may take.
pub const LAST_RITES: Duration = Duration::from_secs(3);
// Whoever waits for the service to exit outlasts the watchdog, so a slow stop is never
// reported as "still running" moments before it ends.
const _: () = assert!(STOP_GRACE.as_secs() + LAST_RITES.as_secs() < autostart::STOP_WAIT.as_secs());
/// How much longer the watchdog waits for a reset that is deleting (never cut mid-delete).
pub const RESET_GRACE: Duration = Duration::from_secs(60);
/// A loop the service cannot do without: if it panics the process ends (and is started again
/// by whoever supervises it) instead of answering half-alive.
pub(crate) async fn vital(name: &'static str, work: impl Future<Output = ()>) {
    use futures::FutureExt;
    if std::panic::AssertUnwindSafe(work).catch_unwind().await.is_err() {
        tracing::error!("the {name} loop failed; the service is ending");
        std::process::exit(1);
    }
}

/// The lock a restart in place hands to its new image.
pub const LOCK_FD_ENV: &str = "RUBBAN_SERVICE_LOCK_FD";

pub fn pidfile(locs: &Locations) -> PathBuf {
    locs.state.join("service.pid")
}

/// The watchdog's part of a stop: this process's pid and address record and the ingest socket.
fn forget_running(locs: &Locations) {
    let _ = std::fs::remove_file(locs.ingest_socket());
    if std::fs::read_to_string(pidfile(locs)).is_ok_and(|p| p.trim() == std::process::id().to_string()) {
        let _ = std::fs::remove_file(pidfile(locs));
        let _ = std::fs::remove_file(addresses_file(locs));
    }
}

pub fn addresses_file(locs: &Locations) -> PathBuf {
    locs.state.join("service.addresses")
}

fn lock_path(locs: &Locations) -> PathBuf {
    locs.state.join("service.lock")
}

/// Only a process whose command line is the Rubban service counts: Python's
/// `python -m rubban.service`, or `rub serve` (either implementation's `rub`).
fn is_rubban_service(pid: i64) -> bool {
    let Ok(out) = std::process::Command::new("/bin/ps").args(["-p", &pid.to_string(), "-o", "command="]).output() else { return false };
    if !out.status.success() {
        return false;
    }
    let text = String::from_utf8_lossy(&out.stdout);
    let words: Vec<&str> = text.split_whitespace().collect();
    let foreground = words.contains(&"serve") && words.iter().any(|w| *w == "rub" || *w == "rubban.cli" || w.ends_with("/rub"));
    words.contains(&"rubban.service") || foreground
}

/// PID of the live Rubban service, or None (checked against the process command line).
pub fn running_pid(locs: &Locations) -> Option<i64> {
    let pid: i64 = std::fs::read_to_string(pidfile(locs)).ok()?.trim().parse().ok()?;
    // SAFETY: signal 0 only checks existence.
    if pid <= 0 || unsafe { libc::kill(pid as libc::pid_t, 0) } != 0 {
        return None;
    }
    is_rubban_service(pid).then_some(pid)
}

fn flock(fd: RawFd, op: libc::c_int) -> bool {
    // SAFETY: fd is an open descriptor.
    unsafe { libc::flock(fd, op) == 0 }
}

fn lock_held(locs: &Locations) -> bool {
    let Ok(f) = std::fs::OpenOptions::new().read(true).write(true).open(lock_path(locs)) else { return false };
    use std::os::fd::AsRawFd;
    if flock(f.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) {
        flock(f.as_raw_fd(), libc::LOCK_UN);
        false
    } else {
        true
    }
}

/// Wait for a starting service to publish its PID.
pub fn wait_running(locs: &Locations, timeout: Duration) -> Option<i64> {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if let Some(pid) = running_pid(locs) {
            return Some(pid);
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    None
}

fn hosts(listen: &Listen) -> Vec<String> {
    match &listen.host {
        Hosts::One(h) => vec![h.clone()],
        Hosts::Many(v) => v.clone(),
    }
}

/// The addresses the board binds; "private" = loopback plus every private address now.
pub fn listen_addresses(listen: &Listen) -> Vec<String> {
    if matches!(&listen.host, Hosts::One(h) if h == cfg::PRIVATE) {
        let mut out = vec!["127.0.0.1".to_string(), "::1".to_string()];
        for (_, a) in rubban_core::hostos::interface_addresses() {
            if cfg::private_address(&a) && !out.contains(&a) {
                out.push(a);
            }
        }
        return out;
    }
    hosts(listen)
}

fn bind_one(addr: SocketAddr) -> std::io::Result<TcpListener> {
    let family = if addr.is_ipv6() { libc::AF_INET6 } else { libc::AF_INET };
    // SAFETY: plain socket calls on a descriptor this function owns until it is handed over.
    unsafe {
        let fd = libc::socket(family, libc::SOCK_STREAM, 0);
        if fd < 0 {
            return Err(std::io::Error::last_os_error());
        }
        let listener = TcpListener::from_raw_fd(fd); // closes on error paths
        let one: libc::c_int = 1;
        let sz = std::mem::size_of::<libc::c_int>() as libc::socklen_t;
        libc::setsockopt(fd, libc::SOL_SOCKET, libc::SO_REUSEADDR, &one as *const _ as *const libc::c_void, sz);
        libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC);
        let rc = match addr {
            SocketAddr::V4(a) => {
                let mut sin: libc::sockaddr_in = std::mem::zeroed();
                sin.sin_family = libc::AF_INET as _;
                sin.sin_port = a.port().to_be();
                sin.sin_addr = libc::in_addr { s_addr: u32::from_ne_bytes(a.ip().octets()) };
                #[cfg(target_os = "macos")]
                {
                    sin.sin_len = std::mem::size_of::<libc::sockaddr_in>() as u8;
                }
                libc::bind(fd, &sin as *const _ as *const libc::sockaddr, std::mem::size_of::<libc::sockaddr_in>() as libc::socklen_t)
            }
            SocketAddr::V6(a) => {
                libc::setsockopt(fd, libc::IPPROTO_IPV6, libc::IPV6_V6ONLY, &one as *const _ as *const libc::c_void, sz);
                let mut sin6: libc::sockaddr_in6 = std::mem::zeroed();
                sin6.sin6_family = libc::AF_INET6 as _;
                sin6.sin6_port = a.port().to_be();
                sin6.sin6_addr = libc::in6_addr { s6_addr: a.ip().octets() };
                sin6.sin6_scope_id = a.scope_id();
                #[cfg(target_os = "macos")]
                {
                    sin6.sin6_len = std::mem::size_of::<libc::sockaddr_in6>() as u8;
                }
                libc::bind(fd, &sin6 as *const _ as *const libc::sockaddr, std::mem::size_of::<libc::sockaddr_in6>() as libc::socklen_t)
            }
        };
        if rc != 0 || libc::listen(fd, 2048) != 0 {
            return Err(std::io::Error::last_os_error());
        }
        Ok(listener)
    }
}

/// One listening socket per address; one that cannot be bound is skipped, logged and added to
/// `failed`, but at least one must be (nothing is ever bound to every interface).
pub fn board_sockets(listen: &Listen, failed: &mut Vec<(String, i64)>) -> std::io::Result<Vec<TcpListener>> {
    let mut socks = vec![];
    for host in listen_addresses(listen) {
        let res = (|| -> std::io::Result<TcpListener> {
            let addr = (host.split('%').next().unwrap_or(&host), listen.port as u16)
                .to_socket_addrs()?
                .next()
                .ok_or_else(|| std::io::Error::other("no address"))?;
            if !cfg::private_address(&addr.ip().to_string()) {
                return Err(std::io::Error::other(format!("{} is not a private address", addr.ip())));
            }
            bind_one(addr)
        })();
        match res {
            Ok(s) => {
                tracing::info!("board listening on {host} port {}", listen.port);
                socks.push(s);
            }
            Err(e) => {
                tracing::warn!("board not listening on {host}: {e}");
                failed.push((host, listen.port));
            }
        }
    }
    if socks.is_empty() {
        return Err(std::io::Error::other(format!("the board could not listen on any address (port {})", listen.port)));
    }
    Ok(socks)
}

fn url(host: &str, port: i64) -> String {
    if host.contains(':') { format!("http://[{host}]:{port}/") } else { format!("http://{host}:{port}/") }
}

fn loopback(host: &str) -> bool {
    match host.split('%').next().unwrap_or("").parse::<IpAddr>() {
        Ok(ip) => ip.is_loopback(),
        Err(_) => host == "localhost",
    }
}

fn pick(hosts: &[String]) -> String {
    hosts.iter().find(|h| loopback(h)).or(hosts.first()).cloned().unwrap_or_default()
}

/// The configured address, for when no running service recorded what it bound.
pub fn board_url(listen: &Listen) -> String {
    let hs: Vec<String> = hosts(listen).into_iter().map(|h| if h == cfg::PRIVATE { "127.0.0.1".into() } else { h }).collect();
    url(&pick(&hs), listen.port)
}

fn record(locs: &Locations) -> Option<Value> {
    serde_json::from_slice(&std::fs::read(addresses_file(locs)).ok()?).ok()
}

/// The board's address as the running service recorded it; None when none runs.
pub fn listening_url(locs: &Locations) -> Option<String> {
    let data = record(locs)?;
    let pid = data.get("pid")?.as_i64()?;
    let bound: Vec<(String, i64)> = data
        .get("addresses")?
        .as_array()?
        .iter()
        .filter_map(|a| Some((a.get(0)?.as_str()?.to_string(), a.get(1)?.as_i64()?)))
        .collect();
    if bound.is_empty() || Some(pid) != running_pid(locs) {
        return None;
    }
    let names: Vec<String> = bound.iter().map(|b| b.0.clone()).collect();
    let host = pick(&names);
    let port = bound.iter().find(|b| b.0 == host)?.1;
    Some(url(&host, port))
}

/// (version, executable) of the running service as it recorded them.
pub fn running_install(locs: &Locations) -> Option<(Option<String>, Option<String>)> {
    let data = record(locs)?;
    if Some(data.get("pid")?.as_i64()?) != running_pid(locs) {
        return None;
    }
    let s = |k: &str| data.get(k).and_then(Value::as_str).map(str::to_string);
    Some((s("version"), s("python")))
}

fn this_executable() -> String {
    std::env::current_exe().map(|p| paths::absolute(&p).to_string_lossy().into_owned()).unwrap_or_default()
}

/// The running service's version when it is not this install at this version.
pub fn foreign_version(locs: &Locations) -> Option<String> {
    let (version, exe) = running_install(locs)?;
    // The program this install starts the service with (rub, also when the desktop app asks).
    let ours = autostart::service_command().first().map(|p| paths::absolute(Path::new(p)).to_string_lossy().into_owned()).unwrap_or_else(this_executable);
    if exe.as_deref() == Some(ours.as_str()) && version.as_deref() == Some(env!("CARGO_PKG_VERSION")) {
        return None;
    }
    Some(version.unwrap_or_else(|| "unknown".into()))
}

/// What `rub up`/`down` print: the recorded address, else the configured one.
pub fn service_url(locs: &Locations) -> Option<String> {
    listening_url(locs).or_else(|| cfg::load_service(&locs.service_config()).ok().map(|s| board_url(&s.listen)))
}

fn mtime(path: &Path) -> Option<f64> {
    let m = std::fs::metadata(path).ok()?.modified().ok()?;
    Some(m.duration_since(std::time::UNIX_EPOCH).ok()?.as_secs_f64())
}

/// One auto-close pass over every project that turned it on; how many it closed.
pub fn auto_close_all(board: &Board) -> usize {
    let mut closed = 0;
    for name in board.active_projects(false) {
        let Some(ws) = board.workspace(Some(&name)) else { continue };
        if ws.tickets.auto_close_days.is_none() {
            continue;
        }
        match rubban_launch::conversation::auto_close(&board.db(), &ws, None) {
            Ok(ids) => closed += ids.len(),
            Err(e) => tracing::error!("auto-close failed for a project; trying again later: {e}"),
        }
    }
    closed
}

#[derive(Debug, thiserror::Error)]
pub enum RunError {
    #[error("another Rubban service is running")]
    AlreadyRunning,
    #[error(transparent)]
    Io(#[from] std::io::Error),
    #[error("{0}")]
    Config(String),
    #[error("{0}")]
    Other(String),
}

/// Serve until stopped. True when the stop was a "Restart server now".
pub async fn serve(locs: Locations, sockets: Vec<TcpListener>) -> Result<bool, RunError> {
    let conn = db::connect(&locs.database()).map_err(|e| RunError::Other(e.to_string()))?;
    let service_cfg = cfg::load_service(&locs.service_config()).map_err(|e| RunError::Config(format!("{} {}", e.code, e.detail)))?;
    let board = Board::new(conn, locs.clone(), service_cfg.clone());
    let stop = Arc::new(Notify::new());
    let restart = Arc::new(std::sync::atomic::AtomicBool::new(false));
    {
        let (stop, restart) = (stop.clone(), restart.clone());
        *board.restart.lock().unwrap_or_else(|p| p.into_inner()) = Some(Box::new(move || {
            restart.store(true, std::sync::atomic::Ordering::SeqCst);
            stop.notify_one();
        }));
    }
    *board.settings_seen.lock().unwrap_or_else(|p| p.into_inner()) = None;
    let started = Instant::now();
    let mut supervised = std::env::var(autostart::SUPERVISED_ENV).as_deref() == Ok("1");
    {
        let b = board.clone();
        let _ = tokio::task::spawn_blocking(move || b.claude_version()).await;
    }
    let changed = Arc::new(Notify::new());
    let ingest = Arc::new(ingest::Service::new(board.clone(), changed.clone()));
    let replayed = ingest.replay_spool();
    if replayed > 0 {
        tracing::info!("replayed {replayed} spooled events");
    }
    let ingest_task = ingest.clone().serve(&locs.ingest_socket()).await?;
    let mut reconciler = Reconciler::new("*", Some(locs.clone()));
    deps::attach_services(&board);
    let _ = tokio::task::spawn_blocking(deps::console_kill_leftovers).await;
    let _ = tokio::task::spawn_blocking(tmux::kill_orphan_viewers).await;
    let _ = repo::prune_console_lines(&board.db(), service_cfg.console.keep_days);
    let mut last_prune = Instant::now();

    let app = app::create_app(board.clone());
    let mut web_tasks = vec![];
    let shutdown = Arc::new(Notify::new());
    for sock in sockets {
        sock.set_nonblocking(true)?;
        let listener = tokio::net::TcpListener::from_std(sock)?;
        let app = app.clone();
        let shutdown = shutdown.clone();
        web_tasks.push(tokio::spawn(async move {
            let svc = app.into_make_service_with_connect_info::<app::Conn>();
            let _ = axum::serve(listener, svc).with_graceful_shutdown(async move { shutdown.notified().await }).await;
        }));
    }
    let consoles_task = {
        let b = board.clone();
        tokio::spawn(vital("consoles", async move {
            loop {
                deps::console_tick(&b).await;
                tokio::time::sleep(CONSOLE_EVERY).await;
            }
        }))
    };
    {
        let stop = stop.clone();
        let (watch_board, watch_locs) = (board.clone(), locs.clone());
        tokio::spawn(vital("signals", async move {
            use tokio::signal::unix::{SignalKind, signal};
            let (Ok(mut term), Ok(mut int)) = (signal(SignalKind::terminate()), signal(SignalKind::interrupt())) else { return };
            tokio::select! { _ = term.recv() => {}, _ = int.recv() => {} }
            stop.notify_one();
            // Watchdog: a stop that has not finished within the grace period (a wedged handler,
            // a hung tmux call), or a second signal, ends the process anyway: a service that
            // ignores SIGTERM blocks `rub down`, restarts and the desktop app's quit. A reset
            // that is deleting gets longer (a second signal still ends it), and what the
            // ordinary stop leaves clean is tidied first.
            let patient = async {
                tokio::time::sleep(STOP_GRACE).await;
                let waited = Instant::now();
                while rubban_core::store::reset::in_progress(&watch_locs) && waited.elapsed() < RESET_GRACE {
                    tokio::time::sleep(Duration::from_millis(250)).await;
                }
            };
            tokio::select! {
                _ = patient => tracing::warn!("stop took longer than {STOP_GRACE:?}; exiting"),
                _ = term.recv() => {}
                _ = int.recv() => {}
            }
            // No console or terminal outlives the service, and no pid/address/socket file of a
            // service that is gone is left behind.
            let _ = tokio::time::timeout(LAST_RITES, deps::stop_services(&watch_board)).await;
            forget_running(&watch_locs);
            std::process::exit(0);
        }));
    }
    let mut last_broadcast: Option<Instant> = None;
    let mut last_auto_close: Option<Instant> = None;
    let mut pending_change = false;
    let mut data_version = None;
    loop {
        ingest.replay_spool();
        ingest.flush_usage();
        // reconcile: plan and apply under the lock, tmux reads off the runtime
        if reconciler.sweep_due() {
            let l = locs.clone();
            let _ = tokio::task::spawn_blocking(move || reconcile::sweep_alone(&l)).await;
        }
        let plans = reconciler.plan(&board.db());
        if let Err(e) = &plans {
            tracing::warn!("reconcile could not be planned: {e}");
        }
        if let Ok(plans) = plans {
            let looks = tokio::task::spawn_blocking(move || reconcile::read(plans)).await.unwrap_or_default();
            match reconciler.apply(&board.db(), looks) {
                Ok(c) if !c.is_empty() => pending_change = true,
                Ok(_) => {}
                Err(e) => tracing::warn!("reconcile failed: {e}"),
            }
        }
        if let Ok(live_ids) = repo::live_launch_ids(&board.db()) {
            board.remote.keep_only(&live_ids);
            ingest.ingest.keep_only_usage(&live_ids);
            deps::composer_keep_only(&board, &live_ids);
        }
        if last_prune.elapsed() >= PRUNE_EVERY {
            let _ = repo::prune_console_lines(&board.db(), board.service().console.keep_days);
            last_prune = Instant::now();
        }
        // trust and access changed in the file apply now; listening stays what was bound
        let seen = mtime(&locs.service_config());
        let applied = *board.settings_seen.lock().unwrap_or_else(|p| p.into_inner());
        if seen != applied || last_broadcast.is_none() {
            *board.settings_seen.lock().unwrap_or_else(|p| p.into_inner()) = seen;
            let path = locs.service_config();
            let read = tokio::task::spawn_blocking(move || cfg::load_service(&path)).await;
            match read {
                Ok(Ok(saved)) => {
                    board.access.refresh_own().await;
                    if mtime(&locs.service_config()) != seen {
                        *board.settings_seen.lock().unwrap_or_else(|p| p.into_inner()) = None;
                    } else {
                        server_routes::apply(&board, saved);
                        tracing::info!("service settings reloaded");
                    }
                }
                Ok(Err(e)) => tracing::warn!("service settings not reloaded: {} {}", e.code, e.detail),
                Err(_) => {}
            }
        }
        if supervised && started.elapsed().as_secs_f64() > autostart::STABLE_AFTER {
            supervised = false;
            autostart::clear_supervised_starts(&locs);
        }
        if last_auto_close.is_none_or(|t| t.elapsed() >= AUTO_CLOSE_EVERY) {
            last_auto_close = Some(Instant::now());
            let b = board.clone();
            if tokio::task::spawn_blocking(move || auto_close_all(&b)).await.unwrap_or(0) > 0 {
                pending_change = true;
            }
        }
        if pending_change || last_broadcast.is_none_or(|t| t.elapsed() >= BROADCAST_EVERY) {
            // Writes by another connection (the CLI, the retention sweep) signal nothing, but
            // views that load their own data must still read them: they count as a change.
            let outside = live::written_elsewhere(&board.db(), &mut data_version);
            let changed = std::mem::take(&mut pending_change) || outside;
            last_broadcast = Some(Instant::now());
            if changed { live::broadcast(&board).await } else { live::broadcast_idle(&board).await }
            deps::terminal_close_dead_sessions(&board).await;
        }
        tokio::select! {
            _ = stop.notified() => break,
            _ = changed.notified() => pending_change = true,
            _ = tokio::time::sleep(RECONCILE_EVERY) => {}
        }
    }
    shutdown.notify_waiters();
    // One deadline for every listener together, not one each.
    let drained = tokio::time::Instant::now() + WEB_DRAIN;
    for mut t in web_tasks {
        if tokio::time::timeout_at(drained, &mut t).await.is_err() {
            t.abort();
        }
    }
    consoles_task.abort();
    deps::stop_services(&board).await;
    ingest_task.abort();
    let _ = std::fs::remove_file(locs.ingest_socket());
    Ok(restart.load(std::sync::atomic::Ordering::SeqCst))
}

/// The service lock a restart in place handed over, when it names this state folder's lock.
fn inherited_lock(locs: &Locations) -> Option<RawFd> {
    let raw = std::env::var(LOCK_FD_ENV).ok();
    // SAFETY: removing an environment variable before any thread reads it.
    unsafe { std::env::remove_var(LOCK_FD_ENV) };
    let fd: RawFd = raw?.parse().ok()?;
    use std::os::unix::fs::MetadataExt;
    let lock = std::fs::metadata(lock_path(locs)).ok()?;
    // SAFETY: fstat on a number that may not be open is harmless (EBADF).
    let mut st: libc::stat = unsafe { std::mem::zeroed() };
    if unsafe { libc::fstat(fd, &mut st) } != 0 {
        return None;
    }
    if (st.st_dev as u64, st.st_ino as u64) != (lock.dev(), lock.ino()) {
        return None;
    }
    // SAFETY: valid descriptor; not inherited by what the service starts.
    unsafe { libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC) };
    Some(fd)
}

/// The same process, a fresh image, the lock still held.
fn restart_in_place(lock_fd: RawFd) -> ! {
    // SAFETY: clear close-on-exec so the new image inherits the lock.
    unsafe { libc::fcntl(lock_fd, libc::F_SETFD, 0) };
    // SAFETY: single-threaded enough at this point; the variable is read by the new image.
    unsafe { std::env::set_var(LOCK_FD_ENV, lock_fd.to_string()) };
    tracing::info!("restarting in place");
    let argv = autostart::service_command();
    use std::os::unix::process::CommandExt;
    let err = std::process::Command::new(&argv[0]).args(&argv[1..]).exec();
    tracing::error!("restart in place failed: {err}");
    std::process::exit(1);
}

/// Run the service in this process. Exactly one per host (an exclusive lock for the whole run).
/// `on_listening` runs once the board's sockets are bound and recorded.
pub fn run_foreground(locs: &Locations, on_listening: Option<&dyn Fn()>) -> Result<(), RunError> {
    paths::ensure_private_dir(&locs.state).map_err(|e| RunError::Other(e.to_string()))?;
    let mut lock_fd = inherited_lock(locs);
    let supervised = std::env::var(autostart::SUPERVISED_ENV).as_deref() == Ok("1");
    if lock_fd.is_none() && supervised && !autostart::note_supervised_start(locs).unwrap_or(true) {
        tracing::error!("restarting too often under the login job; not starting again");
        return Ok(());
    }
    if lock_fd.is_none() {
        use std::os::unix::fs::OpenOptionsExt;
        let f = std::fs::OpenOptions::new().read(true).write(true).create(true).truncate(false).mode(paths::FILE_MODE).open(lock_path(locs))?;
        lock_fd = Some(f.into_raw_fd());
    }
    let lock_fd = lock_fd.expect("lock");
    let close = |fd| {
        // SAFETY: our own descriptor.
        unsafe { libc::close(fd) };
    };
    if !flock(lock_fd, libc::LOCK_EX | libc::LOCK_NB) {
        close(lock_fd);
        return Err(RunError::AlreadyRunning);
    }
    let result = (|| -> Result<bool, RunError> {
        let mut listen = cfg::load_service(&locs.service_config()).map_err(|e| RunError::Config(format!("{} {}", e.code, e.detail)))?.listen;
        // Side-by-side trial with the Python service on one install: `RUBBAN_PORT` moves this
        // service's port without touching the shared rubban.toml.
        if let Some(port) = std::env::var("RUBBAN_PORT").ok().and_then(|v| v.parse::<u16>().ok()).filter(|p| *p >= 1024) {
            listen.port = port.into();
        }
        let mut failed = vec![];
        let sockets = board_sockets(&listen, &mut failed)?;
        let bound: Vec<Value> = sockets
            .iter()
            .filter_map(|s| s.local_addr().ok())
            .map(|a| json!([a.ip().to_string(), a.port()]))
            .collect();
        let failed: Vec<Value> = failed.iter().map(|(h, p)| json!([h, p])).collect();
        let pid = std::process::id();
        let rec = json!({"pid": pid, "addresses": bound, "failed": failed, "version": env!("CARGO_PKG_VERSION"), "python": this_executable()});
        paths::write_private_file(&addresses_file(locs), rec.to_string().as_bytes()).map_err(|e| RunError::Other(e.to_string()))?;
        paths::write_private_file(&pidfile(locs), pid.to_string().as_bytes()).map_err(|e| RunError::Other(e.to_string()))?;
        let restart = (|| {
            if let Some(f) = on_listening {
                f();
            }
            let rt = tokio::runtime::Runtime::new()?;
            let restart = rt.block_on(serve(locs.clone(), sockets));
            // Work still on a blocking thread (a reset deleting, a tmux call) gets to finish,
            // but a hung one cannot keep a stopped service alive for ever.
            rt.shutdown_timeout(RESET_GRACE);
            restart
        })();
        let restart_now = matches!(restart, Ok(true));
        if !restart_now && std::fs::read_to_string(pidfile(locs)).is_ok_and(|p| p.trim() == pid.to_string()) {
            let _ = std::fs::remove_file(pidfile(locs));
            let _ = std::fs::remove_file(addresses_file(locs));
        }
        restart
    })();
    match result {
        Ok(true) => restart_in_place(lock_fd),
        Ok(false) => {
            close(lock_fd);
            Ok(())
        }
        Err(e) => {
            close(lock_fd);
            Err(e)
        }
    }
}

/// Start the service in the background (survives the CLI and the terminal); its PID once it
/// is up and listening, or None (see service.log).
pub fn start_detached(locs: &Locations) -> Option<i64> {
    let log_path = locs.state.join("service.log");
    let _ = paths::ensure_private_dir(log_path.parent()?);
    use std::os::unix::fs::OpenOptionsExt;
    use std::os::unix::process::CommandExt;
    let log = std::fs::OpenOptions::new().create(true).append(true).mode(paths::FILE_MODE).open(&log_path).ok()?;
    let argv = autostart::service_command();
    let mut cmd = std::process::Command::new(&argv[0]);
    cmd.args(&argv[1..]).stdin(std::process::Stdio::null()).stdout(log.try_clone().ok()?).stderr(log);
    // SAFETY: setsid, sysconf and fcntl are async-signal-safe; child side before exec only.
    unsafe {
        cmd.pre_exec(|| {
            libc::setsid();
            // Only stdin, stdout and stderr reach the service (Python's Popen: close_fds).
            let max = match libc::sysconf(libc::_SC_OPEN_MAX) {
                n if n > 0 => n.min(65536) as libc::c_int,
                _ => 1024,
            };
            for fd in 3..max {
                libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC);
            }
            Ok(())
        });
    }
    let mut child = cmd.spawn().ok()?;
    let mut pid = wait_running(locs, Duration::from_secs(5));
    if pid.is_none() && child.try_wait().ok().flatten().is_none() {
        pid = wait_running(locs, Duration::from_secs(10));
    }
    pid
}

/// Stop the service and wait for it to exit.
pub fn stop(locs: &Locations, timeout: Duration) -> bool {
    let mut pid = running_pid(locs);
    if pid.is_none() && lock_held(locs) {
        pid = wait_running(locs, Duration::from_secs(5));
    }
    let Some(pid) = pid else { return false };
    // SAFETY: signalling a process we identified as the service.
    unsafe { libc::kill(pid as libc::pid_t, libc::SIGTERM) };
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        let mut status = 0;
        // SAFETY: reaps only our own child; ECHILD otherwise.
        if unsafe { libc::waitpid(pid as libc::pid_t, &mut status, libc::WNOHANG) } == pid as libc::pid_t {
            return true;
        }
        // SAFETY: existence check.
        if unsafe { libc::kill(pid as libc::pid_t, 0) } != 0 {
            return true;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    false
}

/// `autostart::ServiceRunner` backed by this module.
pub struct Runner;

impl autostart::ServiceRunner for Runner {
    fn running_pid(&self, locs: &Locations) -> Option<i64> {
        running_pid(locs)
    }
    fn stop(&self, locs: &Locations, timeout: Duration) -> bool {
        stop(locs, timeout)
    }
    fn wait_running(&self, locs: &Locations, timeout: Duration) -> Option<i64> {
        wait_running(locs, timeout)
    }
    fn start_detached(&self, locs: &Locations) -> Option<i64> {
        start_detached(locs)
    }
}

/// `python -m rubban.service`: prepare the folders and run in the foreground.
pub fn main_entry() -> i32 {
    let _ = tracing_subscriber::fmt().with_env_filter(tracing_subscriber::EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into())).try_init();
    let locs = paths::resolve();
    let roots = cfg::every_protected_root(&locs, true).unwrap_or_default();
    if let Err(e) = paths::prepare(&locs, &roots) {
        tracing::error!("rubban service: {e}");
        return 1;
    }
    match run_foreground(&locs, None) {
        Ok(()) => 0,
        Err(RunError::AlreadyRunning) => {
            tracing::info!("another Rubban service is running; exiting");
            0
        }
        Err(e) => {
            tracing::error!("rubban service: {e}");
            let _ = std::io::stderr().flush();
            1
        }
    }
}
