//! owner: service-core agent
//!
//! The single authorisation point (FR-064): every authenticated route calls `authorize` exactly
//! once (through `app::guard` or `app::allowed`). Every active user may do everything except the
//! owner-only actions.

use crate::auth::User;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Action {
    SessionEnd,
    MeRead,
    MeUpdate,
    BoardRead,
    CardOpen,
    SessionType,
    SessionTerminal,
    RoomClear,
    SessionAnswer,
    UsersManage,
    ConversationStart,
    ConversationResume,
    ConversationBranch,
    ConversationStop,
    ConversationRename,
    ConversationArchive,
    ConversationClear,
    ConversationPin,
    ConversationImplement,
    ProjectStart,
    ProjectStop,
    ProjectSettings,
    PlanReview,
    BriefEdit,
    SpaceEdit,
    PromptEdit,
    SessionLock,
    ConversationRestart,
    FileNote,
    PartnerShell,
    Console,
    Setup,
}

impl Action {
    /// The Python `StrEnum` value.
    pub fn as_str(self) -> &'static str {
        use Action::*;
        match self {
            SessionEnd => "session.end",
            MeRead => "me.read",
            MeUpdate => "me.update",
            BoardRead => "board.read",
            CardOpen => "card.open",
            SessionType => "session.type",
            SessionTerminal => "session.terminal",
            RoomClear => "room.clear",
            SessionAnswer => "session.answer",
            UsersManage => "users.manage",
            ConversationStart => "conversation.start",
            ConversationResume => "conversation.resume",
            ConversationBranch => "conversation.branch",
            ConversationStop => "conversation.stop",
            ConversationRename => "conversation.rename",
            ConversationArchive => "conversation.archive",
            ConversationClear => "conversation.clear",
            ConversationPin => "conversation.pin",
            ConversationImplement => "conversation.implement",
            ProjectStart => "project.start",
            ProjectStop => "project.stop",
            ProjectSettings => "project.settings",
            PlanReview => "plan.review",
            BriefEdit => "brief.edit",
            SpaceEdit => "space.edit",
            PromptEdit => "prompt.edit",
            SessionLock => "session.lock",
            ConversationRestart => "conversation.restart",
            FileNote => "file.note",
            PartnerShell => "partner.shell",
            Console => "console",
            Setup => "setup",
        }
    }
}

/// What changes Rubban's own configuration, opens a shell or the console, or sets up: the owner's.
pub const OWNER_ONLY: &[Action] = &[
    Action::UsersManage,
    Action::ProjectSettings,
    Action::BriefEdit,
    Action::SpaceEdit,
    Action::PartnerShell,
    Action::Console,
    Action::Setup,
];

pub fn authorize(user: &User, action: Action, _target: Option<&str>) -> bool {
    if OWNER_ONLY.contains(&action) {
        return user.is_owner;
    }
    true
}
