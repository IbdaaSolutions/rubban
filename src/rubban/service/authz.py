"""The single authorisation point (FR-064).

Every authenticated route calls :func:`authorize` exactly once with (user, action, target).
In the MVP every active user is allowed everything except user management, which is the owner's.
Roles, per-workspace access or SSO groups later change only this module.
"""

from __future__ import annotations

from enum import StrEnum

from rubban.service.auth import User


class Action(StrEnum):
    SESSION_END = "session.end"
    ME_READ = "me.read"
    ME_UPDATE = "me.update"
    BOARD_READ = "board.read"
    CARD_OPEN = "card.open"
    SESSION_TYPE = "session.type"
    SESSION_TERMINAL = "session.terminal"
    ROOM_CLEAR = "room.clear"
    SESSION_ANSWER = "session.answer"  # answer a permission request (Constitution IV exception)
    USERS_MANAGE = "users.manage"
    # 002: conversations, projects, plans, briefs and spaces (contracts/service-api.md).
    CONVERSATION_START = "conversation.start"
    CONVERSATION_RESUME = "conversation.resume"
    CONVERSATION_BRANCH = "conversation.branch"
    CONVERSATION_STOP = "conversation.stop"
    CONVERSATION_RENAME = "conversation.rename"
    CONVERSATION_ARCHIVE = "conversation.archive"
    CONVERSATION_CLEAR = "conversation.clear"
    CONVERSATION_PIN = "conversation.pin"
    # From a reviewed plan (FR-044): stops plan conversations and starts normal ones, so a role
    # given this must hold both conversation.start and conversation.stop.
    CONVERSATION_IMPLEMENT = "conversation.implement"
    PROJECT_START = "project.start"
    PROJECT_STOP = "project.stop"
    PROJECT_SETTINGS = "project.settings"
    PLAN_REVIEW = "plan.review"
    BRIEF_EDIT = "brief.edit"
    SPACE_EDIT = "space.edit"
    # 006: shared saved prompts, locking a session against typing from the board, restart.
    PROMPT_EDIT = "prompt.edit"
    SESSION_LOCK = "session.lock"
    # Stop then resume as one action (006 R5): a role given this must hold both
    # conversation.stop and conversation.resume.
    CONVERSATION_RESTART = "conversation.restart"
    # 007: place, change and remove notes and marks on a file's versions (Rubban's own record;
    # sending them is session.type).
    FILE_NOTE = "file.note"
    # 007 W9.4: open the member's partner shell, a login shell on the host outside any session.
    PARTNER_SHELL = "partner.shell"
    # 009: open and use the rub console, a board terminal that runs rub commands only.
    CONSOLE = "console"
    # 012: set up and manage projects, agents, the lead's folder and scan folders, run the
    # readiness check, delete removed records and reset Rubban (FR-026, FR-031, FR-032).
    SETUP = "setup"


# What changes Rubban's own configuration is the owner's (D-11 keeps everything else open).
# A partner shell is full shell access with no session around it: the owner's too (W9.4). So is
# the rub console, which can change everything Rubban manages (009 FR-003), and 012's setup.
OWNER_ONLY = frozenset(
    {Action.USERS_MANAGE, Action.PROJECT_SETTINGS, Action.BRIEF_EDIT, Action.SPACE_EDIT,
     Action.PARTNER_SHELL, Action.CONSOLE, Action.SETUP}
)  # fmt: skip


def authorize(user: User, action: Action, target: str | None = None) -> bool:
    del target  # MVP policy does not distinguish targets; roles later will
    if action in OWNER_ONLY:
        return user.is_owner
    return True
