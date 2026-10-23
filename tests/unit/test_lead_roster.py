from __future__ import annotations

from pathlib import Path

from rubban import paths
from rubban.config import models as cfg
from rubban.launch import lead


def ws(tmp_path: Path) -> cfg.Workspace:
    return cfg.Workspace.model_validate(
        {
            "name": "demo",
            "root": str(tmp_path / "root"),
            "members": [
                {"name": "api", "path": str(tmp_path / "root" / "api"), "role": "Owns the API"},
                {"name": "web", "path": str(tmp_path / "root" / "web")},
            ],
        }
    )


def test_roster_lists_members_and_messaging(tmp_path: Path) -> None:
    text = lead.roster(ws(tmp_path))
    assert "**api** — Owns the API" in text and "**web** — -" in text
    assert str(tmp_path / "root" / "api") in text
    for tool in ("ListAgents", "SendMessage", "notify_when_idle"):
        assert tool in text
    assert "{{" not in text


def test_a_role_is_never_read_for_placeholders(tmp_path: Path) -> None:
    """A member's role is text: one written as "{{plan}}" stays as written (review I10)."""
    base = ws(tmp_path)
    api = base.members[0].model_copy(update={"role": "Keeps {{plan}} and {{brief}} literally"})
    w = base.model_copy(update={"members": (api, *base.members[1:])})
    assert "**api** — Keeps {{plan}} and {{brief}} literally" in lead.roster(w)


def test_roster_contains_no_member_instructions(tmp_path: Path) -> None:
    w = ws(tmp_path)
    for m in w.members:
        m.path.mkdir(parents=True)
        (m.path / "CLAUDE.md").write_text(f"SECRET-RULES-OF-{m.name}\n")
    assert "SECRET-RULES-OF" not in lead.roster(w)


def test_lead_folder_is_rubban_owned(tmp_path: Path, locs: paths.Locations) -> None:
    w = ws(tmp_path)
    folder = lead.write_folder(locs, w)
    assert folder.is_relative_to(locs.state)
    assert (folder / "CLAUDE.md").stat().st_mode & 0o777 == 0o600
    assert not any(folder.is_relative_to(m.path) for m in w.members)


def test_roster_explains_room_mentions(tmp_path: Path) -> None:
    text = lead.roster(ws(tmp_path))
    assert "`@all`" in text and "`@<member> (<address>)`" in text  # FR-085; 011 addresses
    assert "notify_when_idle: true" in text
    assert "exactly as written" in text  # the user's words are relayed unaltered


# --- 011: the conversation's own section (contracts/session-instructions.md) ---


def test_ticket_text_for_a_starting_member_and_a_lead() -> None:
    from rubban.launch import lead

    member = lead.ticket_text(lead.TicketPrompt(ref="RB-7", address="RB-7", starting=True,
                                                lead=False))  # fmt: skip
    assert "conversation `RB-7`" in member and "address in it is\n`RB-7`" in member
    assert "[[title:" in member and "never through any display helper" in member  # research H2
    assert "request-agent" not in member  # only the lead brings members in
    later = lead.TicketPrompt(ref="RB-7", address="RB-7-lead", starting=False, lead=True,
                              roster=[("RB-7-api", "api")], rub="/opt/rub {{ref}}")  # fmt: skip
    text = lead.ticket_text(later)
    assert "[[title:" not in text  # only the ticket's first thread names it
    assert "- `RB-7-api` — api" in text
    assert "`/opt/rub {{ref}} ticket request-agent <member>`" in text  # put in once, never re-read
    assert "{{" not in text.replace("/opt/rub {{ref}}", "")
    empty = lead.ticket_text(lead.TicketPrompt(ref="RB-7", address="RB-7", starting=True,
                                               lead=True))  # fmt: skip
    assert "- (none yet)" in empty and "[[title:" in empty
