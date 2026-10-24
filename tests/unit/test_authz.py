"""FR-064: the single authorisation point and its MVP policy (T062)."""

from __future__ import annotations

import pytest

from rubban.service import auth
from rubban.service.authz import OWNER_ONLY, Action, authorize


def user(*, owner: bool) -> auth.User:
    return auth.User(
        id="u",
        username="u",
        display_name="u",
        is_owner=owner,
        locale=None,
        theme="system",
        palette="ember",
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


def test_006_prompts_and_locks_are_any_signed_in_users() -> None:
    """006 clarify Q4: saved prompts are shared, and anyone signed in may lock a session."""
    for action in (Action.PROMPT_EDIT, Action.SESSION_LOCK, Action.CONVERSATION_RESTART):
        assert action not in OWNER_ONLY
        assert authorize(user(owner=False), action)


def test_007_notes_are_any_signed_in_users_and_settings_the_owners() -> None:
    """Notes and marks are the board's own record, like reviews; turning tools on changes
    Rubban's configuration, so it stays the owner's (research W1)."""
    assert Action.FILE_NOTE not in OWNER_ONLY
    assert authorize(user(owner=False), Action.FILE_NOTE)
    assert not authorize(user(owner=False), Action.PROJECT_SETTINGS)


def test_007_the_partner_shell_is_the_owners() -> None:
    """W9.4: a shell on the host, outside any session, is the owner's alone."""
    assert Action.PARTNER_SHELL in OWNER_ONLY
    assert not authorize(user(owner=False), Action.PARTNER_SHELL)
    assert authorize(user(owner=True), Action.PARTNER_SHELL)


def test_the_rub_console_is_the_owners() -> None:
    """009 FR-003: the console can change everything Rubban manages, so only the owner opens it."""
    assert Action.CONSOLE in OWNER_ONLY
    assert not authorize(user(owner=False), Action.CONSOLE)
    assert authorize(user(owner=True), Action.CONSOLE)


def test_012_setup_is_the_owners() -> None:
    """012 (FR-026, FR-031, FR-032): setting up and managing projects, agents, scan folders, the
    readiness check and the danger zone change Rubban's own configuration, like project settings.
    A signed-out caller never reaches authorize: the route's guard refuses it first (FR-064)."""
    assert Action.SETUP == "setup"
    assert Action.SETUP in OWNER_ONLY
    assert authorize(user(owner=True), Action.SETUP)
    assert not authorize(user(owner=False), Action.SETUP)
