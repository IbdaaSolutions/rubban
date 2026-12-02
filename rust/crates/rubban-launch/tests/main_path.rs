//! The main path against a private tmux server and a fake `claude` (as Python's
//! tests/integration/test_conversation_launch.py): a start records the launch, passes the
//! session id Rubban chose, claims the member's folder, writes the settings file with its hooks
//! and runs in its own window; a second start in the folder is refused; a stop ends it.
//!
//! One test in its own process: it sets PATH and the tmux socket for the whole process.

use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::time::{Duration, Instant};

use rubban_core::config::models::{self as cfg, Member, Workspace};
use rubban_core::launch::tmux;
use rubban_core::paths::Locations;
use rubban_core::store::{db, repo};
use rubban_launch::conversation as conv;

fn wait(mut pred: impl FnMut() -> bool) -> bool {
    let end = Instant::now() + Duration::from_secs(8);
    while Instant::now() < end {
        if pred() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    false
}

struct KillServer(String);

impl Drop for KillServer {
    fn drop(&mut self) {
        let _ = std::process::Command::new("tmux").args(["-L", &self.0, "kill-server"]).output();
    }
}

#[test]
fn start_claims_the_folder_writes_settings_and_stops() {
    if rubban_core::hostos::which("tmux").is_none() {
        panic!("tmux is required for this test");
    }
    let tmp = tempfile::tempdir().unwrap();
    let base = std::fs::canonicalize(tmp.path()).unwrap();
    let bin = base.join("bin");
    std::fs::create_dir_all(&bin).unwrap();
    let log = base.join("argv.log");
    let fake = bin.join("claude");
    std::fs::write(&fake, format!("#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{}'\nexec sleep 60\n", log.display())).unwrap();
    std::fs::set_permissions(&fake, std::fs::Permissions::from_mode(0o755)).unwrap();
    let socket = format!("rubban-test-{}", &uuid::Uuid::new_v4().simple().to_string()[..8]);
    let _cleanup = KillServer(socket.clone());
    // SAFETY: the only test in this process; set before any thread reads the environment.
    unsafe {
        std::env::set_var("PATH", format!("{}:{}", bin.display(), std::env::var("PATH").unwrap_or_default()));
        std::env::set_var("RUBBAN_TMUX_SOCKET", &socket);
        std::env::set_var("RUBBAN_TMUX_CONF", "/dev/null");
        std::env::set_var("CLAUDE_CONFIG_DIR", base.join("claude-home"));
    }
    conv::set_claude_version_reader(Some(|| Some(vec![99, 0, 0])));

    let locs = Locations { config: base.join("config"), state: base.join("state"), runtime: base.join("run") };
    let root = base.join("root");
    std::fs::create_dir_all(root.join("api/.git")).unwrap();
    let mut ws = Workspace::new("demo", &root);
    ws.members.push(Member::new("api", root.join("api")));
    ws.tickets.folder_limit = 1;
    cfg::save_workspace(&locs, &ws).unwrap();
    let ws = cfg::load_workspace(&locs.workspaces().join("demo.toml"), Some(&locs)).unwrap();
    let conn = db::connect(&locs.database()).unwrap();

    let s = conv::start(&locs, &conn, &ws, &conv::StartOpts { member: Some("api".into()), ..Default::default() }).unwrap();
    let c = repo::get_conversation(&conn, &s.conversation_id).unwrap().unwrap();
    assert_eq!(c.state, "running");
    let sid = c.claude_session_id.clone().unwrap();
    let folder = root.join("api");
    assert_eq!(repo::folder_holder(&conn, &folder.to_string_lossy()).unwrap(), Some(c.id.clone()));
    assert!(wait(|| std::fs::read_to_string(&log).is_ok_and(|t| t.contains(&format!("--session-id={sid}")))));
    let launch = repo::get_launch(&conn, &s.launch_id).unwrap().unwrap();
    assert_eq!((launch.tmux_window.as_str(), launch.session_name.as_deref()), ("DE-1", Some("DE-1")));
    assert!(tmux::windows("rub_demo_api").unwrap().iter().any(|w| w.name == "DE-1" && !w.dead));
    // The settings file: per launch, owner-only, every hook carrying this launch's secret.
    let settings = launch.settings_path.clone().unwrap();
    assert!(settings.ends_with(&format!("{}.settings.json", s.launch_id)));
    assert_eq!(std::fs::metadata(&settings).unwrap().permissions().mode() & 0o777, 0o600);
    let v: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(&settings).unwrap()).unwrap();
    let hook = v["hooks"]["SessionStart"][0]["hooks"][0]["command"].as_str().unwrap();
    assert!(hook.contains("--ws demo --member api") && hook.contains(&format!("--launch={}", s.launch_id)));
    assert_eq!(launch.argv.iter().find(|a| a.starts_with("--settings=")).unwrap(), &format!("--settings={settings}"));
    assert!(!launch.argv.iter().any(|a| a.contains("dangerously") || a.contains("bypass")));
    assert!(Path::new(&settings).with_file_name(format!("{}.statusline.json", s.launch_id)).exists());
    let kinds: Vec<String> = repo::lifecycle_events(&conn, &c.id).unwrap().into_iter().map(|e| e.kind).collect();
    assert_eq!(kinds, ["started"]);

    // At the folder's limit a second start is refused, naming the holder; nothing is left behind.
    let err = conv::start(&locs, &conn, &ws, &conv::StartOpts { member: Some("api".into()), alongside: true, ..Default::default() })
        .unwrap_err();
    let refused = err.refused().expect("a refusal");
    assert_eq!(refused.code, "folder_held");
    assert_eq!(refused.params["conversation"], serde_json::json!(c.id));
    let count: i64 = conn.query_row("SELECT COUNT(*) FROM conversation", [], |r| r.get(0)).unwrap();
    assert_eq!(count, 1);

    assert!(conv::stop(&conn, &ws, &c.id, "cli", None, Some(&locs)).unwrap());
    assert_eq!(repo::get_conversation(&conn, &c.id).unwrap().unwrap().state, "stopped");
    assert_eq!(repo::folder_holder(&conn, &folder.to_string_lossy()).unwrap(), None);
}
