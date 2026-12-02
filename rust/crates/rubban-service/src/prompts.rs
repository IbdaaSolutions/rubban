//! owner: service-projects agent
//!
//! Port of service/prompts.py: saved prompts (006 US1, research R7), shared chips that fill the
//! board's message box. Never sent by themselves (Principle IV): the limits are a message's
//! (`composer::text_problem`), and a slash command may only be `/compact` (FR-003). Validation
//! only; storage is `repo` (`saved_prompt`). Error codes are language-neutral.

use std::collections::HashMap;

use serde_json::{Map, Value, json};

use rubban_core::config::models::Workspace;
use rubban_core::store::repo;

use crate::composer::text_problem;

pub const ALLOWED_COMMANDS: &[&str] = &["/compact"];
pub const SCOPES: &[&str] = &["project", "member", "lead"];
pub const LABEL_MAX: usize = 80;

/// A refused prompt body; `code` is the 400 error code.
#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
#[error("{code}")]
pub struct PromptInvalidError {
    pub code: &'static str,
}

fn invalid(code: &'static str) -> PromptInvalidError {
    PromptInvalidError { code }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NewPrompt {
    pub scope: String,
    pub member: Option<String>,
    pub label: String,
    pub text: String,
}

/// A chip's label: 1-80 characters once trimmed, one line, no control characters.
pub fn label_problem(label: &str) -> Option<&'static str> {
    let trimmed = label.trim();
    if trimmed.is_empty() {
        return Some("label_empty");
    }
    if trimmed.chars().count() > LABEL_MAX {
        return Some("label_too_long");
    }
    if label.chars().any(char::is_control) {
        return Some("control_characters"); // newline and tab included
    }
    None
}

/// A message's own limits, then the slash allowlist: a text starting with `/` must be one
/// allowed command exactly (surrounding whitespace aside).
pub fn prompt_text_problem(text: &str) -> Option<&'static str> {
    if let Some(p) = text_problem(text) {
        return Some(p);
    }
    let stripped = text.trim();
    if stripped.starts_with('/') && !ALLOWED_COMMANDS.contains(&stripped) {
        return Some("slash_not_allowed");
    }
    None
}

fn string(body: &Map<String, Value>, key: &str) -> Result<String, PromptInvalidError> {
    match body.get(key) {
        Some(Value::String(s)) => Ok(s.clone()),
        _ => Err(invalid("bad_request")),
    }
}

/// A new prompt's fields, checked in the order the contract lists its errors.
pub fn check_new(body: &Map<String, Value>, ws: &Workspace) -> Result<NewPrompt, PromptInvalidError> {
    if body.keys().any(|k| !["scope", "member", "label", "text"].contains(&k.as_str())) {
        return Err(invalid("bad_request"));
    }
    let scope = match body.get("scope") {
        Some(Value::String(s)) if SCOPES.contains(&s.as_str()) => s.clone(),
        _ => return Err(invalid("bad_scope")),
    };
    let member = body.get("member").unwrap_or(&Value::Null);
    if scope == "member" {
        match member {
            Value::String(m) if ws.members.iter().any(|x| &x.name == m) => {}
            _ => return Err(invalid("unknown_member")),
        }
    } else if !member.is_null() {
        return Err(invalid("bad_request")); // only a member's prompt names a member
    }
    let (label, text) = (string(body, "label")?, string(body, "text")?);
    if let Some(problem) = label_problem(&label).or_else(|| prompt_text_problem(&text)) {
        return Err(invalid(problem));
    }
    let member = if scope == "member" { member.as_str().map(str::to_string) } else { None };
    Ok(NewPrompt { scope, member, label: label.trim().to_string(), text })
}

/// A change's (label, text), either left out as None; the scope is fixed at creation.
pub fn check_change(body: &Map<String, Value>) -> Result<(Option<String>, Option<String>), PromptInvalidError> {
    if body.is_empty() || body.keys().any(|k| k != "label" && k != "text") {
        return Err(invalid("bad_request"));
    }
    let label = if body.contains_key("label") { Some(string(body, "label")?) } else { None };
    let text = if body.contains_key("text") { Some(string(body, "text")?) } else { None };
    let problems = [label.as_deref().and_then(label_problem), text.as_deref().and_then(prompt_text_problem)];
    if let Some(p) = problems.into_iter().flatten().next() {
        return Err(invalid(p));
    }
    Ok((label.map(|l| l.trim().to_string()), text))
}

/// `Prompt` of contracts/service-api.md; `created_by` is a display name.
pub fn prompt_json(p: &repo::SavedPrompt, names: &HashMap<String, (String, bool)>) -> Value {
    let (name, removed) = match names.get(&p.created_by) {
        Some((n, r)) => (Some(n.clone()), *r),
        None => (None, false),
    };
    json!({
        "id": p.id, "scope": p.scope, "member": p.member, "label": p.label, "text": p.text,
        "created_by": name, "created_by_removed": removed, "created_at": p.created_at,
        "updated_at": p.updated_at,
    })
}
