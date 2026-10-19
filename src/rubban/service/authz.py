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


OWNER_ONLY = frozenset({Action.USERS_MANAGE})


def authorize(user: User, action: Action, target: str | None = None) -> bool:
    del target  # MVP policy does not distinguish targets; roles later will
    if action in OWNER_ONLY:
        return user.is_owner
    return True
