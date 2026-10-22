"""Saved prompts (006 US1, research R7): shared chips that fill the board's message box.

A saved prompt is text the owner keeps for reuse. It is never sent by itself: tapping it only
fills the box, and the owner still presses Send, through the composer's own guards (Principle
IV). So the limits are those of a message (``composer.MAX_CHARS``, ``composer.text_problem``),
and a text that is a slash command may only be one the board can send through a guarded path:
``/compact`` (FR-003). Everything else a session would read as a command is refused here.

Validation only; storage is ``repo`` (``saved_prompt``, schema v13). Error codes are
language-neutral (Constitution XI); the board translates them.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass

from rubban.config import models as cfg
from rubban.service.composer import text_problem
from rubban.store import repo

ALLOWED_COMMANDS = ("/compact",)
SCOPES = ("project", "member", "lead")
LABEL_MAX = 80


class PromptInvalidError(ValueError):
    """A refused prompt body; ``code`` is the 400 error code (contracts/service-api.md)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class NewPrompt:
    scope: str
    member: str | None
    label: str
    text: str


def label_problem(label: str) -> str | None:
    """A chip's label: 1-80 characters once trimmed, one line, no control characters."""
    if not label.strip():
        return "label_empty"
    if len(label.strip()) > LABEL_MAX:
        return "label_too_long"
    if any(unicodedata.category(ch) == "Cc" for ch in label):  # newline and tab included
        return "control_characters"
    return None


def prompt_text_problem(text: str) -> str | None:
    """A message's own limits, then the slash allowlist: a text that starts with ``/`` must be
    one allowed command exactly (surrounding whitespace aside), never a command with more."""
    problem = text_problem(text)
    if problem is not None:
        return problem
    stripped = text.strip()
    if stripped.startswith("/") and stripped not in ALLOWED_COMMANDS:
        return "slash_not_allowed"
    return None


def _string(body: Mapping[str, object], key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str):
        raise PromptInvalidError("bad_request")
    return value


def check_new(body: Mapping[str, object], ws: cfg.Workspace) -> NewPrompt:
    """A new prompt's fields, checked in the order the contract lists its errors."""
    if set(body) - {"scope", "member", "label", "text"}:
        raise PromptInvalidError("bad_request")
    scope, member = body.get("scope"), body.get("member")
    if not isinstance(scope, str) or scope not in SCOPES:
        raise PromptInvalidError("bad_scope")
    if scope == "member":
        if not isinstance(member, str) or member not in {m.name for m in ws.members}:
            raise PromptInvalidError("unknown_member")
    elif member is not None:
        raise PromptInvalidError("bad_request")  # only a member's prompt names a member
    label, text = _string(body, "label"), _string(body, "text")
    for problem in (label_problem(label), prompt_text_problem(text)):
        if problem is not None:
            raise PromptInvalidError(problem)
    return NewPrompt(scope, member if scope == "member" else None, label.strip(), text)


def check_change(body: Mapping[str, object]) -> tuple[str | None, str | None]:
    """A change's (label, text), either left out as None; the scope is fixed at creation."""
    if not body or set(body) - {"label", "text"}:
        raise PromptInvalidError("bad_request")
    label = _string(body, "label") if "label" in body else None
    text = _string(body, "text") if "text" in body else None
    problems = (
        label_problem(label) if label is not None else None,
        prompt_text_problem(text) if text is not None else None,
    )
    for problem in problems:
        if problem is not None:
            raise PromptInvalidError(problem)
    return (label.strip() if label is not None else None), text


def prompt_json(p: repo.SavedPrompt, names: Mapping[str, tuple[str, bool]]) -> dict[str, object]:
    """``Prompt`` of contracts/service-api.md; ``created_by`` is a display name, and
    ``created_by_removed`` says that user was removed, as a message's ``user_removed`` does."""
    name, removed = names.get(p.created_by, (None, False))
    return {
        "id": p.id, "scope": p.scope, "member": p.member, "label": p.label, "text": p.text,
        "created_by": name, "created_by_removed": removed, "created_at": p.created_at,
        "updated_at": p.updated_at,
    }  # fmt: skip
