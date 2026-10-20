"""FR-064: the single authorisation point and its MVP policy (T062)."""

from __future__ import annotations

import pytest

from rubban.service import auth
from rubban.service.authz import OWNER_ONLY, Action, authorize


def user(*, owner: bool) -> auth.User:
    return auth.User(
        id="u", username="u", display_name="u", is_owner=owner, locale=None, theme="system"
    )


@pytest.mark.parametrize("action", list(Action))
def test_owner_may_do_everything(action: Action) -> None:
    assert authorize(user(owner=True), action)


@pytest.mark.parametrize("action", list(Action))
def test_other_users_may_do_everything_but_manage_users(action: Action) -> None:
    assert authorize(user(owner=False), action) is (action not in OWNER_ONLY)


def test_targets_do_not_change_the_mvp_policy() -> None:
    for action in Action:
        for owner in (True, False):
            u = user(owner=owner)
            assert authorize(u, action, "some-card") == authorize(u, action)


def test_002_owner_only_actions_change_rubbans_own_config() -> None:
    assert {Action.PROJECT_SETTINGS, Action.BRIEF_EDIT, Action.SPACE_EDIT} <= OWNER_ONLY
    for action in (Action.CONVERSATION_START, Action.CONVERSATION_RESUME, Action.PROJECT_START):
        assert authorize(user(owner=False), action)  # D-11: trusted users start and resume
