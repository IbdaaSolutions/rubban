use std::os::unix::fs::PermissionsExt;

use super::*;
use crate::store::{db, search};

fn open() -> (tempfile::TempDir, Connection) {
    let d = tempfile::tempdir().expect("tempdir");
    std::fs::set_permissions(d.path(), std::fs::Permissions::from_mode(0o700)).expect("chmod");
    let conn = db::connect(&d.path().join("rubban.db")).expect("connect");
    (d, conn)
}

fn launch(conn: &Connection, ws: &str, member: &str) -> String {
    record_launch(
        conn,
        &NewLaunch {
            workspace: ws,
            member: Some(member),
            kind: "member_session",
            tmux_session: "s",
            tmux_window: "w",
            ..Default::default()
        },
    )
    .unwrap()
}

/// A start creates ticket, conversation, launch and claim together; the folder admits one
/// running conversation; the session binds, the record keeps a message (searchable), and ending
/// the launch frees the folder.
#[test]
fn conversation_and_claim_main_path() {
    let (d, conn) = open();
    let folder = d.path().join("api");
    std::fs::create_dir(&folder).unwrap();
    let folder = folder.to_str().unwrap();
    let lid = launch(&conn, "demo", "api");
    let cid = transaction(&conn, || {
        let t = create_ticket(&conn, "demo", "RB", "api", None, "board", false, None)?;
        let cid = create_conversation(
            &conn,
            &CreateConversation {
                workspace: "demo",
                member: Some("api"),
                folder: Some(folder),
                ticket_id: Some(&t.id),
                ..Default::default()
            },
        )?;
        claim_folder(&conn, folder, &cid, &lid, None, 1)?;
        link_launch(&conn, &lid, &cid, None, None)?;
        Ok(cid)
    })
    .unwrap();
    let other = create_conversation(
        &conn,
        &CreateConversation { workspace: "demo", member: Some("web"), ..Default::default() },
    )
    .unwrap();
    let held = claim_folder(&conn, folder, &other, &lid, None, 1).unwrap_err();
    assert!(matches!(&held, StoreError::FolderHeld { holder, .. } if *holder == cid));
    assert_eq!(held.code(), Some("folder_held"));

    assert_eq!(bind_launch_session(&conn, &lid, "S1", None).unwrap().as_deref(), Some(cid.as_str()));
    assert_eq!(current_session(&conn, &lid).unwrap(), Some((cid.clone(), Some("S1".into()))));
    let mentions = vec!["web".to_owned()];
    add_conversation_message(
        &conn,
        &NewMessage {
            conversation_id: &cid,
            author: "user",
            text: "Fix the login page\nplease",
            mentions: &mentions,
            max_age_days: Some(365),
            max_messages: Some(100),
            ..Default::default()
        },
    )
    .unwrap();
    assert!(title_from_first_message(&conn, &cid, "Fix the login page\nplease").unwrap());
    let c = get_conversation(&conn, &cid).unwrap().unwrap();
    assert_eq!(c.title, "Fix the login page");
    assert_eq!(c.thread_ref, "");
    let page = conversation_messages(&conn, &cid, None, 200, None, None).unwrap();
    assert_eq!(page.messages.len(), 1);
    let stored: String = conn.query_row("SELECT mentions FROM room_message", [], |r| r.get(0)).unwrap();
    assert_eq!(stored, r#"["web"]"#);
    let hits = search::search(&conn, "login", &["demo".into()], &Default::default()).unwrap();
    assert_eq!(hits.hits.len(), 2); // the message and the ticket's title

    end_launch(&conn, &lid, Some("cli")).unwrap();
    assert!(folder_holders(&conn, folder).unwrap().is_empty());
    assert_eq!(last_stop(&conn, "demo", "api", "member_session").unwrap().unwrap().0, "cli");
}

/// A purge deletes a removed agent's own records and nothing else: a shared ticket and the
/// other agent's thread stay, and records made under the name after the removal (a new agent
/// that took the name) are never purged.
#[test]
fn purge_deletes_only_the_removed_agents_records() {
    let (_d, conn) = open();
    let t = create_ticket(&conn, "demo", "RB", "web", None, "board", false, None).unwrap();
    let web = create_conversation(
        &conn,
        &CreateConversation { workspace: "demo", member: Some("web"), ticket_id: Some(&t.id), ..Default::default() },
    )
    .unwrap();
    add_to_roster(&conn, &t.id, "api", "user", "mention", "board", None).unwrap();
    let api = create_conversation(
        &conn,
        &CreateConversation {
            workspace: "demo",
            member: Some("api"),
            ticket_id: Some(&t.id),
            thread_ref: "api",
            ..Default::default()
        },
    )
    .unwrap();
    let alone = create_ticket(&conn, "demo", "RB", "api", None, "board", false, None).unwrap();
    create_conversation(
        &conn,
        &CreateConversation { workspace: "demo", member: Some("api"), ticket_id: Some(&alone.id), ..Default::default() },
    )
    .unwrap();
    let lid = launch(&conn, "demo", "api");
    link_launch(&conn, &lid, &api, Some("S-api"), None).unwrap();
    for (cid, text) in [(&web, "web keeps this"), (&api, "api loses this")] {
        add_conversation_message(
            &conn,
            &NewMessage { conversation_id: cid, author: "user", text, ..Default::default() },
        )
        .unwrap();
    }
    mark_removed_agent(&conn, "demo", "api", "id-api", None).unwrap();
    assert_eq!(name_held(&conn, "demo", "api").unwrap(), Some("removed"));

    let purged = purge_removed(&conn, Some("demo"), None, None).unwrap();
    assert_eq!((purged.agents, purged.threads, purged.tickets), (1, 2, 1));
    assert!(get_conversation(&conn, &api).unwrap().is_none());
    assert!(get_launch(&conn, &lid).unwrap().is_none());
    assert!(get_ticket(&conn, &alone.id).unwrap().is_none());
    assert!(get_conversation(&conn, &web).unwrap().is_some());
    assert!(get_ticket(&conn, &t.id).unwrap().is_some());
    let removed: i64 = conn
        .query_row("SELECT removed FROM ticket_agent WHERE ticket_id = ? AND agent = 'api'", [&t.id], |r| r.get(0))
        .unwrap();
    assert_eq!(removed, 1);
    assert_eq!(search::search(&conn, "keeps", &["demo".into()], &Default::default()).unwrap().hits.len(), 1);
    assert!(search::search(&conn, "loses", &["demo".into()], &Default::default()).unwrap().hits.is_empty());
    assert_eq!(name_held(&conn, "demo", "api").unwrap(), None);

    // A later agent took the name; an old removal label for it must not purge its records.
    let newer = create_conversation(
        &conn,
        &CreateConversation { workspace: "demo", member: Some("api"), ..Default::default() },
    )
    .unwrap();
    conn.execute(
        "INSERT INTO removed_agent (workspace, name, agent_id, removed_at) VALUES ('demo', 'api', 'id-old', ?)",
        ["2000-01-01T00:00:00.000+00:00"],
    )
    .unwrap();
    purge_removed(&conn, Some("demo"), Some("api"), None).unwrap();
    assert!(get_conversation(&conn, &newer).unwrap().is_some());
}
