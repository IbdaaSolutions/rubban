//! Folder claims (R4; 011 D-30: up to the project's limit of running conversations).

use std::os::unix::fs::MetadataExt;
use std::path::Path;

use rusqlite::{Connection, params};
use unicode_normalization::UnicodeNormalization;

use super::{exists, first_column, is_constraint, query_opt};
use crate::store::db::{Result, StoreError, now, realpath};

/// Claim a real folder for a launch's conversation. Call it inside `transaction` with the
/// launch record. FolderHeld when the folder already holds `limit` running conversations (or
/// this one runs already); AlreadyInTicket when the conversation's ticket already has a running
/// thread for the same agent (011 FR-020).
pub fn claim_folder(
    conn: &Connection,
    folder: &str,
    conversation_id: &str,
    launch_id: &str,
    at: Option<&str>,
    limit: usize,
) -> Result<()> {
    let folder = canonical_folder(folder); // older rows were respelt once (db migration 11)
    let holders = folder_holders(conn, &folder)?;
    if holders.iter().any(|h| h == conversation_id) || holders.len() >= limit {
        return Err(StoreError::FolderHeld {
            holder: holders.first().cloned().unwrap_or_else(|| conversation_id.to_owned()),
            holders: if holders.is_empty() { vec![conversation_id.to_owned()] } else { holders },
            folder,
        });
    }
    let twin: Option<String> = query_opt(
        conn,
        "SELECT f.conversation_id FROM folder_claim f JOIN conversation c \
         ON c.id = f.conversation_id JOIN conversation me ON me.id = ? \
         WHERE c.ticket_id = me.ticket_id AND c.member IS me.member AND c.id != me.id",
        [conversation_id],
        |r| r.get(0),
    )?;
    if let Some(holder) = twin {
        return Err(StoreError::AlreadyInTicket { holder });
    }
    match conn.execute(
        "INSERT INTO folder_claim (folder, conversation_id, launch_id, claimed_at) VALUES (?, ?, ?, ?)",
        params![folder, conversation_id, launch_id, at.map(str::to_owned).unwrap_or_else(now)],
    ) {
        Ok(_) => Ok(()),
        // the conversation holds another folder already
        Err(e) if is_constraint(&e) && e.to_string().contains("folder_claim.conversation_id") => {
            Err(StoreError::FolderHeld {
                folder,
                holder: conversation_id.to_owned(),
                holders: vec![conversation_id.to_owned()],
            })
        }
        Err(e) => Err(e.into()),
    }
}

/// One spelling per folder, so a folder reached two ways is still one claim (FR-012): links
/// resolved, and each existing component spelled as it is on disk (case-insensitive file
/// systems). A part that does not exist yet is kept as given.
pub fn canonical_folder(folder: &str) -> String {
    let real = realpath(folder);
    let parts: Vec<&str> = real.split('/').filter(|p| !p.is_empty()).collect();
    let mut out = String::from("/");
    for (i, part) in parts.iter().enumerate() {
        let candidate = Path::new(&out).join(part);
        if std::fs::symlink_metadata(&candidate).is_err() {
            let mut rest = Path::new(&out).to_path_buf();
            for p in &parts[i..] {
                rest.push(p);
            }
            return rest.to_string_lossy().into_owned();
        }
        let name = on_disk(&out, part);
        out = Path::new(&out).join(name).to_string_lossy().into_owned();
    }
    out
}

fn fold(s: &str) -> String {
    s.nfc().collect::<String>().to_lowercase()
}

/// The name `part` has in `parent` as stored: itself when listed as is, else the one entry the
/// filesystem matched it to (case or Unicode form differing).
fn on_disk(parent: &str, part: &str) -> String {
    let Ok(entries) = std::fs::read_dir(parent) else { return part.to_owned() };
    let names: Vec<String> =
        entries.filter_map(|e| e.ok()).map(|e| e.file_name().to_string_lossy().into_owned()).collect();
    if names.iter().any(|n| n == part) {
        return part.to_owned();
    }
    let want = fold(part);
    let matches: Vec<&String> = names.iter().filter(|n| fold(n) == want).collect();
    if matches.len() == 1 {
        let a = std::fs::metadata(Path::new(parent).join(part));
        let b = std::fs::metadata(Path::new(parent).join(matches[0]));
        if let (Ok(a), Ok(b)) = (a, b) {
            if a.dev() == b.dev() && a.ino() == b.ino() {
                return matches[0].clone();
            }
        }
    }
    part.to_owned()
}

/// Respell claims recorded before `canonical_folder` knew about case. A row whose new spelling
/// is already claimed stays. Run once, by database migration 11.
pub fn normalise_claims(conn: &Connection) -> Result<()> {
    for folder in first_column(conn, "SELECT folder FROM folder_claim", [])? {
        let new = canonical_folder(&folder);
        if new != folder {
            match conn.execute("UPDATE folder_claim SET folder = ? WHERE folder = ?", params![new, folder]) {
                Ok(_) => {}
                Err(e) if is_constraint(&e) => {}
                Err(e) => return Err(e.into()),
            }
        }
    }
    Ok(())
}

/// Every running conversation holding a folder, oldest claim first.
pub fn folder_holders(conn: &Connection, folder: &str) -> Result<Vec<String>> {
    first_column(
        conn,
        "SELECT conversation_id FROM folder_claim WHERE folder = ? ORDER BY claimed_at, rowid",
        [canonical_folder(folder)],
    )
}

pub fn folder_holder(conn: &Connection, folder: &str) -> Result<Option<String>> {
    Ok(folder_holders(conn, folder)?.into_iter().next())
}

pub fn launch_claims(conn: &Connection, launch_id: &str) -> Result<bool> {
    exists(conn, "SELECT 1 FROM folder_claim WHERE launch_id = ?", [launch_id])
}

pub fn release_claim(conn: &Connection, launch_id: &str) -> Result<()> {
    conn.execute("DELETE FROM folder_claim WHERE launch_id = ?", [launch_id])?;
    Ok(())
}

/// Every reconciler tick: no ended launch keeps a folder.
pub fn release_ended_claims(conn: &Connection) -> Result<usize> {
    Ok(conn.execute(
        "DELETE FROM folder_claim WHERE launch_id NOT IN \
         (SELECT id FROM launch_record WHERE ended_at IS NULL)",
        [],
    )?)
}

/// After /clear the launch's folder belongs to the conversation that took over.
pub fn move_claim(conn: &Connection, launch_id: &str, conversation_id: &str) -> Result<()> {
    conn.execute(
        "UPDATE folder_claim SET conversation_id = ? WHERE launch_id = ?",
        params![conversation_id, launch_id],
    )?;
    Ok(())
}
