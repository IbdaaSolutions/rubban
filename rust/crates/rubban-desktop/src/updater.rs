//! App updates, the desktop side (017 T006, T013–T015; research U3, U4, U6, U7, U10). The app is
//! the only process that asks the release page. This worker checks at start and then every 24
//! hours of wall-clock time while checks are on, and when the board leaves a `check` request. It
//! writes `<state>/updates.json` for the board. On the first start it asks once whether to check,
//! only in the app window and never answering for the user; nothing is sent before a yes.
//!
//! Installing (Rust Mac app only): the offered file is downloaded into `<state>/updates/`,
//! checked against `SHA256SUMS` and the API digest, unpacked into a hidden folder beside the app,
//! and checked again (bundle id, version, signature). Then the app is swapped in place, the new
//! copy is started through LaunchServices (as Finder starts it: one Dock tile, an active app), and
//! the old one waits up to 60 s for it to say it started; if it doesn't, the old app is put back.
//! Nothing is ever killed by name or pattern: only the pid the new app wrote into the marker.
//!
//! It runs on a thread of its own, never on the event loop or in the start path, so a release
//! page that can't be reached delays nothing (SC-004).

use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::Arc;
use std::sync::atomic::Ordering;
use std::time::{Duration, Instant};

use rubban_core::autostart::{self, AutostartError};
use rubban_core::paths::{self, Locations};
use rubban_core::store::db;
use rubban_core::updates::{self, AppKind, Channel, InstallResult, Offer, Pending, Request, Settings, State, WhenFound};
use serde_json::{Value, json};

use crate::tray::Ctx;
use crate::{UserEvent, server, single};

const EVERY: Duration = Duration::from_secs(24 * 60 * 60);
const TICK: Duration = Duration::from_secs(2);
const APP: AppKind = AppKind::RustMacos;
const APP_NAME: &str = "Rubban Rust.app";
const BUNDLE_ID: &str = "io.github.rubban.desktop.rust";
/// Beside the installed app: the unpacked new version waits here (one fixed name, so it can
/// always be found and cleared).
const STAGE: &str = ".rubban-update";
const PREVIOUS: &str = ".Rubban Rust.app.previous";
const ASIDE: &str = ".Rubban Rust.app.failed";
/// How long the old app waits for the new one to say it started (research U6).
const WAIT: Duration = Duration::from_secs(60);
/// How much longer a just-installed server may take to start after a restart's own wait.
const FIRST_START_WAIT: Duration = Duration::from_secs(45);
/// The steps of finishing an update in the new version, as the window shows them.
pub const FINISH_STEPS: [&str; 3] = ["desktop.updating_step_quit", "desktop.updating_step_server", "desktop.updating_step_board"];
/// Files in the work folder that clearing downloads must leave alone.
pub const INSTALL_MARKER: &str = "installing.json";

pub fn start(ctx: Arc<Ctx>) {
    std::thread::spawn(move || run(&ctx));
}

fn installed() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

fn run(ctx: &Arc<Ctx>) {
    let locs = &ctx.locs;
    let mut st = updates::read_state(locs).unwrap_or_default();
    st.installed = installed().to_string();
    st.app = APP.word().into();
    st.app_pid = Some(std::process::id());
    updates::drop_stale(&mut st, installed());
    if st.install.as_ref().is_some_and(|i| busy(&i.state)) {
        st.install = None; // a download or install that a quit or crash cut short
    }
    clear_downloads(&updates::work_dir(locs)); // partial files from such a cut
    if !pending_usable(&st, None) {
        st.pending = None;
        if !swap_in_progress(locs) {
            clear_stage(); // never under an old app still waiting to roll back
        }
    }
    st.can_install = st.offered.is_some() && can_install();
    save(locs, &st);

    if matches!(updates::load_settings(locs), Ok(Settings { check: None, .. })) {
        // On a thread of its own, so a choice made on the board or in the menu while the
        // question is open is acted on at once.
        let asker = ctx.clone();
        std::thread::spawn(move || {
            if let Some(yes) = asker.ask_answer(asker.t("desktop.updates.ask", &[])) {
                // Only if nobody chose meanwhile.
                if let Err(e) = updates::update_settings(&asker.locs, |s| s.check = s.check.or(Some(yes))) {
                    eprintln!("rubban-desktop: update settings not saved: {e}");
                }
            }
        });
    }

    // Downloaded and checked last time, to install at this start (FR-009).
    if let Ok(s) = updates::load_settings(locs)
        && s.checks_on()
        && s.when_found == WhenFound::InstallNextStart
        && st.pending.as_ref().is_some_and(|p| p.verified && !failed_before(&st, &p.version, false))
        && install(ctx, &mut st)
    {
        return; // the new app runs; this one is quitting
    }

    let mut checked_this_run = false;
    let mut used: Option<(Channel, Option<String>, WhenFound)> = None;
    while !ctx.stop.load(Ordering::SeqCst) {
        let loaded = updates::load_settings(locs);
        let asked = updates::take_request_if(locs, Request::Check);
        let install_asked = updates::take_request_if(locs, Request::Install);
        match loaded {
            Ok(s) if s.checks_on() => {
                // A changed channel or skip re-chooses at once (another newer version may fit).
                let changed = used.as_ref().is_some_and(|(c, k, w)| *c != s.channel || *k != s.skipped || *w != s.when_found);
                if s.skipped.is_some() && st.offered.as_ref().is_some_and(|o| s.skipped.as_deref() == Some(o.version.as_str())) {
                    // Gone at once, even if the re-check below can't reach the release page.
                    st.offered = None;
                    st.pending = None;
                    st.result = Some("up_to_date".into());
                    clear_stage();
                    save(locs, &st);
                }
                let mut did_check = false;
                if asked || changed || !checked_this_run || due(&st) {
                    checked_this_run = true;
                    did_check = true;
                    let next = updates::check(&st, installed(), &s, APP, db::now());
                    if ctx.stop.load(Ordering::SeqCst) {
                        break; // quitting: forget_pid owns the file now
                    }
                    st = next;
                    if !pending_usable(&st, st.offered.as_ref().map(|o| o.version.as_str())) {
                        st.pending = None;
                    }
                    let offered = st.offered.as_ref().map(|o| o.version.clone());
                    // A record about no version, or about one a newer offer replaces, says nothing
                    // now. One for the offered version (or with nothing offered: a skip) stays, so a
                    // version that failed is not retried on its own.
                    let replaced = |v: &str| {
                        let newer = offered.as_deref().and_then(updates::Version::parse);
                        newer.is_some_and(|n| updates::Version::parse(v).is_none_or(|old| n > old))
                    };
                    if st.install.as_ref().is_some_and(|i| i.version.as_deref().is_none_or(replaced)) {
                        st.install = None;
                    }
                    st.can_install = st.offered.is_some() && can_install();
                    save(locs, &st);
                }
                used = Some((s.channel, s.skipped.clone(), s.when_found));
                if install_asked {
                    if install(ctx, &mut st) {
                        return;
                    }
                } else if did_check
                    && s.when_found != WhenFound::Notify
                    && st.can_install
                    && st.pending.is_none()
                    && let Some(o) = st.offered.clone()
                    && !failed_before(&st, &o.version, true)
                {
                    // Only right after a check, so a network failure is tried again at the next one.
                    fetch_and_record(ctx, &mut st, &o, false);
                }
            }
            other => {
                if install_asked {
                    fail(locs, &mut st, "checks_off", None); // the board must not wait on it forever
                }
                // Off (or unasked). An unreadable file leaves downloads alone: it may be a typo.
                if st.result.as_deref() != Some("off") || st.offered.is_some() || st.pending.is_some() {
                    st.result = Some("off".into());
                    st.failure = None;
                    st.offered = None;
                    st.pending = None;
                    st.can_install = false;
                    if other.is_ok() {
                        clear_downloads(&updates::work_dir(locs));
                        clear_stage();
                    }
                    save(locs, &st);
                }
                checked_this_run = false; // turning checks on checks at once
                used = None;
            }
        }
        std::thread::sleep(TICK);
    }
}

fn due(st: &State) -> bool {
    updates::check_due(st, EVERY)
}

fn save(locs: &Locations, st: &State) {
    if let Err(e) = updates::write_state(locs, st) {
        eprintln!("rubban-desktop: update state not saved: {e}");
    }
}

/// On quit: the board must stop counting this app as running (its pid may be reused).
pub fn forget_pid(locs: &Locations) {
    if let Some(mut st) = updates::read_state(locs)
        && st.app_pid == Some(std::process::id())
    {
        st.app_pid = None;
        save(locs, &st);
    }
}

/// Downloaded files go when checks are turned off (contracts/updates-api.md). The folder itself
/// and an install in progress stay.
fn clear_downloads(dir: &Path) {
    let Ok(entries) = std::fs::read_dir(dir) else { return };
    for e in entries.flatten() {
        if e.file_name() != INSTALL_MARKER && e.file_type().is_ok_and(|t| t.is_file()) {
            let _ = std::fs::remove_file(e.path());
        }
    }
}

/// The `.app` this program runs from: `<bundle>.app/Contents/MacOS/rubban-desktop`.
pub fn bundle() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?.canonicalize().ok()?;
    let b = exe.parent()?.parent()?.parent()?;
    (b.extension().is_some_and(|x| x == "app")).then(|| b.to_path_buf())
}

fn stage_dir() -> Option<PathBuf> {
    Some(bundle()?.parent()?.join(STAGE))
}

fn clear_stage() {
    if let Some(d) = stage_dir() {
        let _ = std::fs::remove_dir_all(d);
    }
}

/// Whether the app can replace itself: it runs from an `.app` whose folder accepts a new entry
/// and a rename (research U6, FR-013). Probed only once there is an offer.
fn can_install() -> bool {
    if !cfg!(target_os = "macos") {
        return false;
    }
    let Some(folder) = bundle().and_then(|b| b.parent().map(Path::to_path_buf)) else { return false };
    let tag = hex_tag();
    let (a, b) = (folder.join(format!(".rubban-update-test-{tag}")), folder.join(format!(".rubban-update-test-{tag}-2")));
    let made = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW)
        .open(&a)
        .and_then(|mut f| f.write_all(b""));
    let ok = made.is_ok() && std::fs::rename(&a, &b).is_ok();
    let _ = std::fs::remove_file(&a);
    let _ = std::fs::remove_file(&b);
    ok
}

fn hex_tag() -> String {
    let n = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0);
    format!("{}-{n:x}", std::process::id())
}

// --- downloading and checking (T013) ------------------------------------------------------------

fn busy(state: &str) -> bool {
    state == "downloading" || state == "installing"
}

/// A version that already failed or rolled back is never retried on its own (only on Install).
/// A download cut by the network is, at the next check (`downloads`: a background download).
fn failed_before(st: &State, version: &str, downloads: bool) -> bool {
    st.install.as_ref().is_some_and(|i| {
        i.version.as_deref() == Some(version) && !busy(&i.state) && !(downloads && i.reason.as_deref() == Some("download"))
    })
}

fn working(locs: &Locations, st: &mut State, what: &str, step: &str, version: &str) {
    st.install = Some(InstallResult { state: what.into(), step: Some(step.into()), version: Some(version.into()), ..Default::default() });
    save(locs, st);
}

/// How often download progress is written (018 FR-001): the board polls every 3 s.
const PROGRESS_EVERY: Duration = Duration::from_millis(500);

/// A pending download is usable while its unpacked app is still there (and, given `version`,
/// for that version).
fn pending_usable(st: &State, version: Option<&str>) -> bool {
    st.pending.as_ref().is_some_and(|p| p.verified && Path::new(&p.path).is_dir() && version.is_none_or(|v| v == p.version))
}

fn fail(locs: &Locations, st: &mut State, reason: &str, version: Option<&str>) {
    st.pending = None;
    st.install = Some(InstallResult { state: "failed".into(), reason: Some(reason.into()), version: version.map(String::from), ..Default::default() });
    clear_stage();
    save(locs, st);
}

/// Download and check `offer`, then record the result: `pending` on success, `install: failed`
/// otherwise. Returns whether it is ready to install. `installing_next`: Install follows at once,
/// so the working record stays (the board shows no gap before the swap).
fn fetch_and_record(ctx: &Ctx, st: &mut State, offer: &Offer, installing_next: bool) -> bool {
    working(&ctx.locs, st, "downloading", "download", &offer.version);
    let keep_going = || !ctx.stop.load(Ordering::SeqCst) && updates::load_settings(&ctx.locs).is_ok_and(|s| s.checks_on());
    let total = offer.file_size;
    let mut last: Option<Instant> = None;
    // The step, and the bytes so far while downloading; never written once quitting.
    let mut report = |step: &str, done: Option<u64>| {
        if ctx.stop.load(Ordering::SeqCst) {
            return;
        }
        let same_step = st.install.as_ref().is_some_and(|i| i.step.as_deref() == Some(step));
        if same_step && done.is_some() && done != total && last.is_some_and(|t| t.elapsed() < PROGRESS_EVERY) {
            return;
        }
        last = Some(Instant::now());
        if let Some(i) = st.install.as_mut() {
            i.step = Some(step.into());
            i.done = done;
            i.total = done.and(total);
        }
        save(&ctx.locs, st);
        if ctx.stop.load(Ordering::SeqCst) {
            forget_pid(&ctx.locs); // quit came in while this was writing: its clear stands
        }
    };
    let got = fetch(&ctx.locs, offer, &keep_going, &mut report);
    if !keep_going() {
        // Quitting or turned off: not a failed install, and the file is no longer ours to write
        // when quitting.
        st.install = None;
        st.pending = None;
        if ctx.stop.load(Ordering::SeqCst) {
            forget_pid(&ctx.locs); // the "downloading" write may have landed after quit's clear
        } else {
            save(&ctx.locs, st);
        }
        return false;
    }
    let ready = match got {
        Ok(p) => {
            st.pending = Some(p);
            if !installing_next {
                st.install = None;
            }
            save(&ctx.locs, st);
            true
        }
        Err(reason) => {
            fail(&ctx.locs, st, reason, Some(&offer.version));
            false
        }
    };
    if ctx.stop.load(Ordering::SeqCst) {
        forget_pid(&ctx.locs); // quit came in while this was writing: its clear stands
    }
    ready
}

/// Steps 1–3 of research U6: download into the work folder, verify, unpack beside the app and
/// check the unpacked app. Any failure leaves nothing behind.
fn fetch(locs: &Locations, offer: &Offer, keep_going: &dyn Fn() -> bool, report: &mut dyn FnMut(&str, Option<u64>)) -> Result<Pending, &'static str> {
    let (Some(name), Some(url), Some(sums_url)) = (&offer.file_name, &offer.file_url, &offer.sums_url) else {
        return Err("no_file");
    };
    // Rebuilt, never taken from the state file as written: only this release's own files.
    let at = |file: &str| format!("{}download/v{}/{file}", updates::RELEASES_PAGE, offer.version);
    if *url != at(name) || *sums_url != at(updates::SUMS_FILE) || name.contains('/') {
        return Err("no_file");
    }
    let app = bundle().ok_or("cannot_install")?;
    let stage = app.parent().ok_or("cannot_install")?.join(STAGE);
    let work = updates::work_dir(locs);
    paths::ensure_private_dir(&work).map_err(|_| "not_saved")?;
    let part = work.join(format!(".part-{}", hex_tag()));
    let done = (|| {
        let sums = updates::fetch_text(sums_url, updates::MAX_SUMS_BYTES).map_err(|_| "download")?;
        let max = offer.file_size.unwrap_or(updates::MAX_FILE_BYTES).min(updates::MAX_FILE_BYTES);
        report("download", Some(0));
        updates::download_to(url, &part, max, keep_going, |n| report("download", Some(n))).map_err(|_| "download")?;
        report("verify", None);
        updates::verify_sha256(&part, &sums, name, offer.digest.as_deref()).map_err(|_| "not_verified")?;
        report("unpack", None);
        let _ = std::fs::remove_dir_all(&stage);
        std::fs::create_dir(&stage).map_err(|_| "cannot_install")?;
        tool("/usr/bin/ditto", &["-x".as_ref(), "-k".as_ref(), part.as_os_str(), stage.as_os_str()]).ok_or("unpack")?;
        report("check", None);
        let new_app = check_staged(&stage, &offer.version)?;
        let signed_by_team = same_team(&app, &new_app)?;
        Ok(Pending { version: offer.version.clone(), path: new_app.to_string_lossy().into_owned(), verified: true, signed_by_team })
    })();
    let _ = std::fs::remove_file(&part);
    if done.is_err() {
        let _ = std::fs::remove_dir_all(&stage);
    }
    done
}

/// Fixed argv, by absolute path: the login `PATH` this app adopts is the user's.
fn tool(program: &str, args: &[&std::ffi::OsStr]) -> Option<String> {
    let out = Command::new(program).args(args).output().ok()?;
    out.status.success().then(|| String::from_utf8_lossy(&out.stdout).trim().to_string())
}

fn plist_value(app: &Path, key: &str) -> Option<String> {
    let info = app.join("Contents/Info.plist");
    tool("/usr/bin/plutil", &["-extract".as_ref(), key.as_ref(), "raw".as_ref(), "-o".as_ref(), "-".as_ref(), info.as_os_str()])
}

/// The unpacked folder holds exactly one app, ours, at `version`, with a valid signature. Run
/// after unpacking and again just before the swap (it may have waited days for the next start).
fn check_staged(stage: &Path, version: &str) -> Result<PathBuf, &'static str> {
    let entries: Vec<_> = std::fs::read_dir(stage).map_err(|_| "unpack")?.flatten().collect();
    let new_app = stage.join(APP_NAME);
    let one = entries.len() == 1 && entries[0].file_name() == APP_NAME && entries[0].file_type().is_ok_and(|t| t.is_dir());
    if !one
        || plist_value(&new_app, "CFBundleIdentifier").as_deref() != Some(BUNDLE_ID)
        || plist_value(&new_app, "CFBundleShortVersionString").as_deref() != Some(version)
    {
        return Err("bad_app");
    }
    tool("/usr/bin/codesign", &["--verify".as_ref(), "--deep".as_ref(), "--strict".as_ref(), new_app.as_os_str()]).ok_or("bad_signature")?;
    Ok(new_app)
}

/// The Developer ID team that signed `app`: `Ok(None)` only for an explicit "not set" (an
/// ad-hoc signature); anything unreadable is an error, never "unsigned".
fn team_of(app: &Path) -> Result<Option<String>, ()> {
    let out = Command::new("/usr/bin/codesign").args(["-dv".as_ref(), app.as_os_str()]).output().map_err(|_| ())?;
    let text = String::from_utf8_lossy(&out.stderr).into_owned(); // codesign -d writes to stderr
    let team = text.lines().find_map(|l| l.strip_prefix("TeamIdentifier=")).ok_or(())?.trim().to_string();
    match team.as_str() {
        "not set" => Ok(None),
        "" => Err(()),
        _ => Ok(Some(team)),
    }
}

/// A signed app only accepts the same team (D-45); an unsigned one records "checked, not signed".
fn same_team(running: &Path, new_app: &Path) -> Result<bool, &'static str> {
    match team_of(running).map_err(|_| "bad_signature")? {
        Some(ours) if team_of(new_app).ok().flatten().as_deref() == Some(ours.as_str()) => Ok(true),
        Some(_) => Err("bad_signature"),
        None => Ok(false),
    }
}

// --- swapping and rolling back (T014) -----------------------------------------------------------

fn marker_path(locs: &Locations) -> PathBuf {
    updates::work_dir(locs).join(INSTALL_MARKER)
}

/// A swap whose new app hasn't confirmed yet: the old app may still roll back.
fn swap_in_progress(locs: &Locations) -> bool {
    read_marker(&marker_path(locs)).is_some_and(|m| m["started"] != true)
}

fn read_marker(path: &Path) -> Option<Value> {
    serde_json::from_slice(&std::fs::read(path).ok()?).ok()
}

fn write_marker(path: &Path, m: &Value) -> bool {
    paths::write_private_file(path, m.to_string().as_bytes()).is_ok()
}

fn pid_alive(pid: u64) -> bool {
    // SAFETY: signal 0 only checks that the process exists.
    pid > 0 && pid <= i32::MAX as u64 && unsafe { libc::kill(pid as libc::pid_t, 0) } == 0
}

/// Every path a swap needs, worked out before the first rename (afterwards `bundle()` means
/// something else).
struct Swap {
    app: PathBuf,
    staged: PathBuf,
    previous: PathBuf,
    /// Where a new app that failed goes while the old one is put back (beside the app).
    aside: PathBuf,
    marker: PathBuf,
    from: String,
    to: String,
}

#[derive(Debug, PartialEq)]
enum Outcome {
    Started,
    RolledBack,
    Failed(&'static str),
}

/// Research U6 steps 4–8. `launch` starts the new app, which writes its pid into the marker
/// (`announce`); `release` gives up the single-instance lock first so the new app can take it.
fn swap(p: &Swap, release: impl FnOnce(), launch: impl FnOnce(&Path) -> std::io::Result<()>, wait: Duration) -> Outcome {
    let _ = std::fs::remove_dir_all(&p.previous); // a stale one from a crash
    if std::fs::rename(&p.app, &p.previous).is_err() {
        return Outcome::Failed("cannot_install");
    }
    if std::fs::rename(&p.staged, &p.app).is_err() {
        let _ = std::fs::rename(&p.previous, &p.app);
        return Outcome::Failed("cannot_install");
    }
    let marker = json!({"from": p.from, "to": p.to, "old_pid": std::process::id(), "started": false});
    if !write_marker(&p.marker, &marker) {
        return if put_back(p) { Outcome::Failed("not_saved") } else { Outcome::Failed("restore") };
    }
    release();
    if launch(&p.app).is_err() {
        let back = put_back(p);
        let _ = std::fs::remove_file(&p.marker);
        return if back { Outcome::RolledBack } else { Outcome::Failed("restore") };
    }
    let until = Instant::now() + wait;
    while Instant::now() < until {
        let m = read_marker(&p.marker);
        if m.as_ref().is_some_and(|m| m["started"] == true) {
            return Outcome::Started;
        }
        if m.as_ref().and_then(new_pid).is_some_and(|pid| !pid_alive(pid)) {
            break; // it exited without starting
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    // Only the pid the new app wrote; wait for it to go so its lock is gone too.
    if let Some(pid) = read_marker(&p.marker).as_ref().and_then(new_pid) {
        stop_pid(pid);
    }
    let back = put_back(p);
    let _ = std::fs::remove_file(&p.marker);
    if back { Outcome::RolledBack } else { Outcome::Failed("restore") }
}

/// The pid the new app wrote into the marker, when it is a live process other than this one.
fn new_pid(m: &Value) -> Option<u64> {
    m["new_pid"].as_u64().filter(|&pid| pid > 1 && pid != u64::from(std::process::id()))
}

/// Stop the new app that never said it started: SIGKILL to its own pid, then wait (up to 5 s)
/// for it to be gone.
fn stop_pid(pid: u64) {
    // SAFETY: a pid the new app wrote for itself into our private marker, checked above.
    unsafe { libc::kill(pid as libc::pid_t, libc::SIGKILL) };
    let until = Instant::now() + Duration::from_secs(5);
    while pid_alive(pid) && Instant::now() < until {
        std::thread::sleep(Duration::from_millis(50));
    }
}

/// At the very start of a new app an update launched: write its pid into the marker, so the old
/// app can tell it exited and stop exactly it on a rollback (it is not the old app's child).
pub fn announce(locs: &Locations) {
    let path = marker_path(locs);
    let Some(mut m) = read_marker(&path) else { return };
    if m["to"].as_str() == Some(installed()) && m["started"] != true && m["new_pid"].is_null() {
        m["new_pid"] = json!(std::process::id());
        write_marker(&path, &m);
    }
}

/// Start `app` the way Finder does, through LaunchServices, after telling it about the app now
/// at that path (it holds another version's record there). `-n`: a new instance, though the old
/// version of the same app still runs.
fn launch_app(app: &Path) -> std::io::Result<()> {
    const LSREGISTER: &str = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister";
    let _ = Command::new(LSREGISTER).arg("-f").arg(app).output();
    let out = Command::new("/usr/bin/open").arg("-n").arg(app).output()?;
    if out.status.success() { Ok(()) } else { Err(std::io::Error::other("open failed")) }
}

/// The old app back in place: the new one is moved aside first (two renames in one folder), and
/// deleted only once the old one is back, so no moment leaves a half-deleted app at the path.
fn put_back(p: &Swap) -> bool {
    let _ = std::fs::remove_dir_all(&p.aside);
    if std::fs::rename(&p.app, &p.aside).is_err() {
        return false;
    }
    if std::fs::rename(&p.previous, &p.app).is_err() {
        let _ = std::fs::rename(&p.aside, &p.app); // the new app stays rather than none
        return false;
    }
    let _ = std::fs::remove_dir_all(&p.aside);
    true
}

/// Install the offered (or pending) version: download it first if needed, then swap. Always
/// answers the request: on failure `install` says why. True when the new app runs and this one
/// is quitting.
fn install(ctx: &Ctx, st: &mut State) -> bool {
    let locs = &ctx.locs;
    let target = st.offered.as_ref().map(|o| o.version.clone()).or_else(|| st.pending.as_ref().map(|p| p.version.clone()));
    let Some(target) = target else {
        fail(locs, st, "nothing_to_install", None);
        return false;
    };
    if !can_install() {
        fail(locs, st, "cannot_install", Some(&target));
        return false;
    }
    if !pending_usable(st, Some(&target)) {
        let Some(offer) = st.offered.clone() else {
            fail(locs, st, "nothing_to_install", None);
            return false;
        };
        if !fetch_and_record(ctx, st, &offer, true) || ctx.stop.load(Ordering::SeqCst) {
            return false; // failed, or the user quit meanwhile: no swap
        }
    }
    let (Some(app), Some(p)) = (bundle(), st.pending.clone()) else {
        fail(locs, st, "cannot_install", Some(&target));
        return false;
    };
    let Some(folder) = app.parent().map(Path::to_path_buf) else {
        fail(locs, st, "cannot_install", Some(&target));
        return false;
    };
    // Only our own stage folder, checked again now: it may have waited since the download.
    let stage = folder.join(STAGE);
    let rechecked = (|| {
        if Path::new(&p.path) != stage.join(APP_NAME) {
            return Err("bad_app");
        }
        let new_app = check_staged(&stage, &p.version)?;
        same_team(&app, &new_app)
    })();
    if let Err(reason) = rechecked {
        fail(locs, st, reason, Some(&p.version));
        ctx.notify("desktop.updates.install_failed", &[]);
        return false;
    }
    working(locs, st, "installing", "swap", &p.version);
    let plan = Swap {
        previous: folder.join(PREVIOUS),
        aside: folder.join(ASIDE),
        staged: PathBuf::from(&p.path),
        marker: marker_path(locs),
        from: installed().into(),
        to: p.version.clone(),
        app,
    };
    let released = std::cell::Cell::new(false);
    let outcome = swap(
        &plan,
        || {
            if let Some(i) = st.install.as_mut() {
                i.step = Some("restart".into()); // the new app is about to start
            }
            save(locs, st);
            single::release();
            released.set(true);
        },
        launch_app,
        WAIT,
    );
    // This app goes on running (a rollback or a failed restore): it takes its lock back.
    if released.get() && outcome != Outcome::Started && !single::claim(locs).unwrap_or(false) {
        ctx.send(UserEvent::Quit(0));
    }
    match outcome {
        Outcome::Started => {
            let _ = std::fs::remove_file(updates::request_path(locs)); // a second click: not the new app's to act on
            ctx.stop.store(true, Ordering::SeqCst);
            ctx.send(UserEvent::Quit(0)); // the new app owns the state file from here
            true
        }
        Outcome::RolledBack => {
            // The old app (this one) is back in place and keeps running.
            st.pending = None;
            st.install = Some(InstallResult { state: "rolled_back".into(), version: Some(p.version), ..Default::default() });
            clear_stage();
            save(locs, st);
            ctx.notify("desktop.updates.rolled_back", &[]);
            false
        }
        Outcome::Failed(reason) => {
            fail(locs, st, reason, Some(&p.version));
            ctx.notify("desktop.updates.install_failed", &[]);
            false
        }
    }
}

/// At start, once this app holds its lock and its event loop runs: finish an update in progress.
/// The new version says it started, waits for the old app to quit, removes the previous copy and
/// restarts a server that still runs the old version (T015; agents live in tmux and are untouched).
pub fn finish_update(ctx: Arc<Ctx>) {
    let path = marker_path(&ctx.locs);
    let Some(mut m) = read_marker(&path) else { return };
    let (from, to) = (m["from"].as_str().unwrap_or_default().to_string(), m["to"].as_str().unwrap_or_default().to_string());
    let old_pid = m["old_pid"].as_u64().unwrap_or(0);
    if to == installed() {
        if m["started"] != true {
            m["started"] = json!(true);
            if !write_marker(&path, &m) {
                return; // the old app rolls back
            }
        }
        // Before the board is first shown (same Init handler, next line there): it waits on this.
        ctx.finishing.store(true, Ordering::SeqCst);
        ctx.send(UserEvent::Updating(0));
        std::thread::spawn(move || {
            let until = Instant::now() + Duration::from_secs(30);
            while pid_alive(old_pid) && Instant::now() < until {
                std::thread::sleep(Duration::from_millis(250));
            }
            if pid_alive(old_pid) {
                ctx.finishing.store(false, Ordering::SeqCst);
                return; // still there: leave the copy and the marker for the next start
            }
            // The old version of this app's own server (the user chose Install) is stopped before
            // the previous copy goes: it runs from inside that copy, and deleting its files under
            // it gets it killed (MEASURED: launchd "last exit reason = OS_REASON_CODESIGNING").
            ctx.send(UserEvent::Updating(1));
            if server::ours_at_version(&ctx.locs, &from) {
                restart_new_server(&ctx);
            }
            ctx.send(UserEvent::Updating(2)); // the board follows once `finishing` is cleared
            if let Some(app) = bundle()
                && let Some(folder) = app.parent()
            {
                let _ = std::fs::remove_dir_all(folder.join(PREVIOUS));
            }
            let _ = std::fs::remove_file(&path);
            ctx.finishing.store(false, Ordering::SeqCst);
        });
    } else if from != installed() || !pid_alive(old_pid) {
        // From another install, or the old app stopped mid-install and the swap was undone.
        let _ = std::fs::remove_file(&path);
    }
}

/// The first run of a just-installed program can take longer than a start's own wait (macOS
/// checks it first): "did not start" is said only once it has had `FIRST_START_WAIT` to (MEASURED
/// after 0.1.9: said for a server that came up moments later).
fn restart_new_server(ctx: &Ctx) {
    match autostart::restart(&ctx.locs, &server::Runner) {
        Ok(Some(_)) => {}
        Err(AutostartError::StillRunning) => ctx.notify("server.not_stopped", &[]),
        Ok(None) | Err(_) => {
            if server::wait_running(&ctx.locs, FIRST_START_WAIT).is_none() {
                ctx.notify("desktop.start_failed", &[]);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_new_app_that_never_starts_is_rolled_back() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path().canonicalize().unwrap(); // /var is a link; private folders refuse links
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap(); // as <state>
        let app = dir.join(APP_NAME);
        let staged = dir.join(STAGE).join(APP_NAME);
        std::fs::create_dir_all(app.join("Contents")).unwrap();
        std::fs::write(app.join("Contents/old"), "0.1.5").unwrap();
        std::fs::create_dir_all(staged.join("Contents")).unwrap();
        std::fs::write(staged.join("Contents/new"), "0.1.6").unwrap();
        let plan = Swap {
            app: app.clone(),
            staged,
            previous: dir.join(PREVIOUS),
            aside: dir.join(ASIDE),
            marker: dir.join(INSTALL_MARKER),
            from: "0.1.5".into(),
            to: "0.1.6".into(),
        };
        // A "new app" that runs and writes its pid, but never `started`: it is stopped. Started
        // through a shell that leaves at once, so the system reaps it, as an app LaunchServices
        // started (never this test's child).
        let marker = plan.marker.clone();
        let pid = std::cell::Cell::new(0u64);
        let never = |_: &Path| {
            let out = Command::new("/bin/sh").args(["-c", "/bin/sleep 30 >/dev/null 2>&1 & echo $!"]).output()?;
            pid.set(String::from_utf8_lossy(&out.stdout).trim().parse().unwrap());
            let mut m = read_marker(&marker).unwrap();
            m["new_pid"] = json!(pid.get());
            assert!(write_marker(&marker, &m));
            Ok(())
        };
        assert_eq!(swap(&plan, || {}, never, Duration::from_millis(600)), Outcome::RolledBack);
        assert!(!pid_alive(pid.get()), "the new app was stopped");
        assert!(app.join("Contents/old").is_file(), "the old app is back in place");
        assert!(!app.join("Contents/new").exists());
        assert!(!plan.previous.exists() && !plan.marker.exists() && !plan.aside.exists());
    }
}
