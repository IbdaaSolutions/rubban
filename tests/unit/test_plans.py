"""Plan documents of lead plan conversations (002 T071; FR-045, Constitution VI plan exception).

Captured from ``<lead folder>/plans/<launch>/`` only, into the conversation that owned the launch
when the document was written; never through a link; bounded work; capped in size and number;
expired by the document's own age with no new message and never brought back; removed on clear
without touching a later conversation's documents (Codex G007 findings 2-5, 7, 8).
"""

from __future__ import annotations

import json
import os
import shutil
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from rubban import paths
from rubban.config import models as cfg
from rubban.launch import settings
from rubban.service import plans
from rubban.service.ingest import Ingest
from rubban.store import db, repo

TOKEN = "plan-secret"
LONG_AGO = "2000-01-01T00:00:00.000+00:00"


def ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).isoformat(timespec="milliseconds")


class Lead:
    def __init__(self, locs: paths.Locations) -> None:
        self.locs = locs
        self.conn = db.connect(locs.database)
        lead = locs.lead_dir("demo")
        paths.ensure_private_dir(lead)
        self.lid = repo.record_launch(
            self.conn, workspace="demo", member=None, kind="lead_session",
            tmux_session="rub_demo_lead", tmux_window="claude", argv=["claude"],
            settings_path=None, cwd=str(lead), hook_token_hash=settings.token_hash(TOKEN),
            launch_mode="new",
        )  # fmt: skip
        self.cid = repo.create_conversation(
            self.conn, workspace="demo", member=None, folder=str(lead), start_mode="plan",
            claude_session_id="s1", bound_source="launch_flag",
        )  # fmt: skip
        repo.link_launch(self.conn, self.lid, self.cid, "s1", at=LONG_AGO)
        self.folder = lead / settings.PLANS_FOLDER / self.lid
        self.folder.mkdir(parents=True)

    def write(self, name: str, text: str | bytes, folder: Path | None = None) -> Path:
        f = (folder or self.folder) / name
        f.write_bytes(text.encode() if isinstance(text, str) else text)
        return f

    def capture(self, cid: str | None = None, age: int | None = None) -> repo.PlanVersion | None:
        return plans.capture(self.conn, self.locs, self.lid, cid or self.cid, age)

    def versions(self, cid: str | None = None) -> list[repo.PlanVersion]:
        return repo.plan_versions(self.conn, cid or self.cid)

    def clear_to(self, session: str = "s2") -> str:
        """``/clear`` in the session: the launch now works in a new conversation."""
        new = repo.create_conversation(
            self.conn, workspace="demo", member=None, folder="/x", origin="after_clear",
            origin_id=self.cid, start_mode="plan", claude_session_id=session, bound_source="hook",
        )  # fmt: skip
        repo.open_launch_session(self.conn, self.lid, new, session, ago(0.0001))
        return new


def aged(f: Path, seconds: float) -> Path:
    os.utime(f, (time.time() - seconds, time.time() - seconds))
    return f


@pytest.fixture
def lead(locs: paths.Locations) -> Lead:
    return Lead(locs)


def test_captures_the_newest_plan_only_when_its_hash_is_new(lead: Lead) -> None:
    older = lead.write("older.md", "# old plan")
    os.utime(older, (time.time() - 60, time.time() - 60))
    lead.write("notes.txt", "not a plan")
    lead.write("current.md", "# Plan\n\n- step one")
    v = lead.capture()
    assert v is not None and v.name == "current.md" and not v.truncated
    assert plans.read_text(lead.locs, v) == "# Plan\n\n- step one"
    assert lead.capture() is None  # same hash: nothing new
    lead.write("current.md", "# Plan\n\n- step one\n- step two")
    assert lead.capture() is not None
    assert len(lead.versions()) == 2
    copy = lead.locs.plan_versions / lead.cid / f"{lead.versions()[0].sha256}.md"
    assert copy.stat().st_mode & 0o077 == 0  # owner-only copy in Rubban's state


def test_a_capture_after_clear_goes_to_the_new_conversation(lead: Lead) -> None:
    """The routing rule (data-model launch_conversation): /clear moves the launch to a new
    conversation; the old plan stays with the old one and the next goes to the new one."""
    aged(lead.write("before.md", "# before /clear"), 30)
    new = lead.clear_to()
    assert lead.capture(new) is None  # written before the new conversation took the launch
    lead.write("after.md", "# after /clear")
    ing = Ingest(lead.conn, locs=lead.locs)
    stop = {
        "v": 2, "ws": "demo", "member": "lead", "event": "Stop", "launch": lead.lid,
        "token": TOKEN, "session_id": "s2", "received_at": ago(0), "reply": "Plan ready.",
    }  # fmt: skip
    assert ing.handle(json.dumps(stop))
    assert [v.name for v in lead.versions(new)] == ["after.md"]
    assert lead.versions() == []  # the earlier conversation never gets the new plan
    forged = stop | {"token": "wrong", "session_id": "s1"}
    lead.write("forged.md", "# not from a verified Stop")
    ing.handle(json.dumps(forged))
    assert lead.versions() == []
    # A late Stop of the earlier session (G007-3): it gets its own plan, never the successor's.
    ing.handle(json.dumps(stop | {"session_id": "s1", "eid": "late", "received_at": ago(0)}))
    assert [v.name for v in lead.versions()] == ["before.md"]


def test_links_and_anything_outside_the_folder_are_refused(lead: Lead, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("not Rubban's")
    (lead.folder / "link.md").symlink_to(outside / "secret.md")
    assert lead.capture() is None  # a link to a file is never followed
    other = lead.locs.lead_dir("demo") / settings.PLANS_FOLDER / "other"
    other.mkdir()
    lead.write("plan.md", "# another launch's plan", other)
    assert lead.capture() is None  # only this launch's folder
    (lead.folder / "link.md").unlink()
    lead.folder.rmdir()
    lead.folder.symlink_to(outside, target_is_directory=True)
    assert lead.capture() is None  # the folder itself is a link
    plans_dir = lead.locs.lead_dir("demo") / settings.PLANS_FOLDER
    shutil.rmtree(plans_dir)
    (outside / lead.lid).mkdir()
    (outside / lead.lid / "p.md").write_text("# through a linked plans folder")
    plans_dir.symlink_to(outside, target_is_directory=True)
    assert lead.capture() is None  # a link higher up is refused too
    plans.clear(lead.conn, lead.locs, lead.cid)
    assert (outside / lead.lid / "p.md").exists()  # clear never deletes through a link
    plans_dir.unlink()
    lead_dir = lead.locs.lead_dir("demo")
    moved = lead_dir.with_name("lead-real")
    lead_dir.rename(moved)
    lead_dir.symlink_to(outside, target_is_directory=True)  # the lead folder itself swapped
    (outside / settings.PLANS_FOLDER / lead.lid).mkdir(parents=True)
    (outside / settings.PLANS_FOLDER / lead.lid / "p.md").write_text("# outside")
    assert lead.capture() is None
    assert lead.versions() == []


def test_member_launches_have_no_plans_folder(lead: Lead) -> None:
    lid = repo.record_launch(
        lead.conn, workspace="demo", member="api", kind="member_session",
        tmux_session="rub_demo_api", tmux_window="claude", argv=["claude"], settings_path=None,
    )  # fmt: skip
    cid = repo.create_conversation(lead.conn, workspace="demo", member="api", folder="/w/api")
    repo.link_launch(lead.conn, lid, cid, "m1", at=LONG_AGO)
    member_plans = lead.locs.lead_dir("demo") / settings.PLANS_FOLDER / lid
    member_plans.mkdir(parents=True)
    (member_plans / "p.md").write_text("# a member never has a Rubban plans folder")
    assert plans.capture(lead.conn, lead.locs, lid, cid) is None


def test_a_long_plan_is_cut_at_256_kb_and_marked(lead: Lead) -> None:
    text = "# Plan\n" + "خطة " * 80_000  # multi-byte: the cut never splits a character
    lead.write("big.md", text)
    v = lead.capture()
    assert v is not None and v.truncated and v.size == len(text.encode())
    kept = plans.read_text(lead.locs, v)
    assert kept is not None and len(kept.encode()) <= plans.MAX_BYTES
    assert "�" not in kept and text.startswith(kept)


def test_reading_is_bounded(lead: Lead, monkeypatch: pytest.MonkeyPatch) -> None:
    """G007-5: a huge document costs at most MAX_BYTES + 1 bytes of reading, and a crowded
    folder at most MAX_ENTRIES names."""
    lead.write("huge.md", b"#" * (8 * 1024 * 1024))
    read: list[int] = []
    real = os.read

    def counting(fd: int, n: int) -> bytes:
        data = real(fd, n)
        read.append(len(data))
        return data

    monkeypatch.setattr(os, "read", counting)
    v = lead.capture()
    monkeypatch.setattr(os, "read", real)
    assert v is not None and v.truncated and v.size == 8 * 1024 * 1024
    assert sum(read) <= plans.MAX_BYTES + 1
    monkeypatch.setattr(plans, "MAX_ENTRIES", 5)
    for i in range(20):
        lead.write(f"n{i}.md", "x")
    with plans._folder(lead.locs, repo.get_launch(lead.conn, lead.lid)) as fd:  # pyright: ignore[reportPrivateUsage, reportArgumentType]
        assert fd is not None and len(plans._entries(fd)) <= 5  # pyright: ignore[reportPrivateUsage]


def test_a_stop_never_waits_for_the_capture(lead: Lead, monkeypatch: pytest.MonkeyPatch) -> None:
    """G007-5: in the service, capture runs on a worker thread with its own connection."""
    import asyncio

    started: list[float] = []

    def slow(*_a: object) -> None:
        started.append(time.monotonic())
        time.sleep(0.5)

    monkeypatch.setattr(plans, "capture", slow)
    ing = Ingest(lead.conn, locs=lead.locs)
    stop = {
        "v": 2, "ws": "demo", "member": "lead", "event": "Stop", "launch": lead.lid,
        "token": TOKEN, "session_id": "s1", "received_at": ago(0), "reply": "Plan ready.",
    }  # fmt: skip

    async def run() -> float:
        t = time.monotonic()
        ing.handle(json.dumps(stop))
        return time.monotonic() - t

    assert asyncio.run(run()) < 0.3
    ing.captures.shutdown(wait=True)
    assert len(started) == 1


def test_returning_to_earlier_content_makes_it_the_latest_again(lead: Lead) -> None:
    """G007-7: A -> B -> A shows A, and a review of A still names the same content."""
    f = lead.write("plan.md", "# A")
    aged(f, 30)
    a = lead.capture()
    aged(lead.write("plan.md", "# B"), 20)
    assert lead.capture() is not None
    aged(lead.write("plan.md", "# A"), 10)
    again = lead.capture()
    assert a is not None and again is not None and again.sha256 == a.sha256
    assert [plans.read_text(lead.locs, v) for v in lead.versions()] == ["# A", "# B"]


def test_at_most_twenty_versions_are_kept(lead: Lead) -> None:
    for i in range(plans.MAX_VERSIONS + 3):
        aged(lead.write("plan.md", f"# version {i}"), 100 - i)
        assert lead.capture() is not None
    kept = lead.versions()
    assert len(kept) == plans.MAX_VERSIONS
    assert plans.read_text(lead.locs, kept[0]) == f"# version {plans.MAX_VERSIONS + 2}"
    files = list((lead.locs.plan_versions / lead.cid).iterdir())
    assert len(files) == plans.MAX_VERSIONS  # dropped versions take their copies with them


def test_old_versions_expire_through_the_sweep_with_no_new_message(lead: Lead) -> None:
    from rubban.service.reconcile import sweep_retention

    w = cfg.Workspace.model_validate({"name": "demo", "root": "/tmp/r", "history": {
        "max_age_days": 30}, "members": [{"name": "api", "path": "/tmp/r/api"}]})  # fmt: skip
    cfg.save_workspace(lead.locs, w)
    aged(lead.write("old.md", "# old"), 40 * 86400)
    old = lead.capture()  # limits unknown here: kept
    assert old is not None
    sweep_retention(lead.conn, lead.locs)
    assert lead.versions() == []
    assert not (lead.locs.plan_versions / lead.cid / f"{old.sha256}.md").exists()
    assert repo.conversation_messages(lead.conn, lead.cid).messages == []  # nothing added
    # G007-8: the source is still there, unchanged; it never comes back with a fresh date.
    plans.capture_open(lead.conn, lead.locs, lead.cid, 30)
    assert lead.capture(age=30) is None and lead.versions() == []
    lead.write("recent.md", "# recent")
    assert lead.capture(age=30) is not None


def test_expired_versions_are_gone_on_read_too(lead: Lead) -> None:
    aged(lead.write("plan.md", "# old"), 40 * 86400)
    assert lead.capture() is not None
    assert plans.latest(lead.conn, lead.locs, lead.cid, None) is not None  # unknown: kept
    assert plans.latest(lead.conn, lead.locs, lead.cid, 30) is None


def test_clear_removes_every_version_and_the_launch_folders(lead: Lead) -> None:
    for i in range(3):
        lead.write("plan.md", f"# v{i}")
        lead.capture()
    plans.clear(lead.conn, lead.locs, lead.cid)
    assert lead.versions() == []
    assert not (lead.locs.plan_versions / lead.cid).exists()
    assert not lead.folder.exists()
    assert lead.locs.lead_dir("demo").is_dir()  # the lead's own folder stays


def test_clearing_an_earlier_conversation_keeps_its_successors_plans(lead: Lead) -> None:
    """G007-2: after /clear one launch serves two conversations; clearing the first removes only
    the documents written while it owned the launch."""
    aged(lead.write("mine.md", "# first conversation"), 30)
    assert lead.capture() is not None
    new = lead.clear_to()
    lead.write("theirs.md", "# second conversation")
    assert lead.capture(new) is not None
    plans.clear(lead.conn, lead.locs, lead.cid)
    assert lead.versions() == []
    assert not (lead.folder / "mine.md").exists()
    assert (lead.folder / "theirs.md").exists()
    assert [v.name for v in lead.versions(new)] == ["theirs.md"]
    assert lead.capture(new) is None and lead.capture() is None  # nothing comes back


# --- final review fixes (Codex final 4, 5, 7) ---------------------------------------------------


def test_a_capture_racing_a_clear_never_brings_the_plan_back(
    lead: Lead, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex final-4: the capture read the plan; the record is cleared before it saves it."""
    import threading

    lead.write("plan.md", "# a plan the user then clears")
    real = plans._read  # pyright: ignore[reportPrivateUsage]
    worker: list[threading.Thread] = []

    def read_then_clear(*args: object) -> object:
        found = real(*args)  # pyright: ignore[reportArgumentType]

        def clear() -> None:
            other = db.connect(lead.locs.database)
            plans.clear(other, lead.locs, lead.cid)
            other.close()

        worker.append(threading.Thread(target=clear))
        worker[0].start()
        time.sleep(0.3)  # the clear has every chance to run now
        return found

    monkeypatch.setattr(plans, "_read", read_then_clear)
    lead.capture()
    worker[0].join(5)
    assert lead.versions() == []
    assert not (lead.locs.plan_versions / lead.cid).exists()


def test_version_copies_never_go_through_a_linked_folder(lead: Lead, tmp_path: Path) -> None:
    """Codex final-5: <state>/plans linked into a member: no plan text is written there."""
    member = tmp_path / "member"
    member.mkdir()
    lead.write("plan.md", "# plan")
    (lead.locs.state / "plans").symlink_to(member, target_is_directory=True)
    with pytest.raises(paths.UnsafeLocationError):
        lead.capture()
    assert not any(member.rglob("*"))


def test_a_conversation_keeps_its_earlier_interval_after_resume_back(lead: Lead) -> None:
    """Codex final-7: A -> /clear B -> /resume A. A's first interval stays A's: its plan from
    then is still A's to capture, and clearing A removes it but never B's."""
    aged(lead.write("a.md", "# A's first plan"), 60)
    new = lead.clear_to()  # B from ~9 s ago
    aged(lead.write("b.md", "# B's plan"), 5)
    repo.reopen_launch_session(lead.conn, lead.lid, "s1", ago(0.00002))  # back to A, ~2 s ago
    v = lead.capture()
    assert v is not None and v.name == "a.md"
    assert lead.capture(new) is not None
    plans.clear(lead.conn, lead.locs, lead.cid)
    assert not (lead.folder / "a.md").exists() and (lead.folder / "b.md").exists()
