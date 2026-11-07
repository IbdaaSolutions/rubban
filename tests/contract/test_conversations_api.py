"""002 contracts/service-api.md "Conversations": the list and one conversation's record (US1);
004 US4: the files its agent replies name, and the route that serves them."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import tracemalloc
import zlib
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rubban import hostos, paths
from rubban.config import models as cfg
from rubban.service import files
from rubban.service.app import create_app
from rubban.store import repo
from tests.contract.conftest import Env, make_env


def _seed(e: Env, n: int = 3) -> list[str]:
    ids = []
    for i in range(n):
        cid = repo.create_conversation(
            e.board.conn, workspace="demo", member="api", folder="/w/api", state="stopped",
            title=f"talk {i}", title_source="user", at=f"2026-10-0{i + 1}T10:00:00.000+00:00",
        )  # fmt: skip
        ids.append(cid)
    return ids


def test_list_needs_sign_in(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    assert e.client.get("/api/v1/projects/demo/conversations").status_code == 401
    assert e.client.get("/api/v1/conversations/x").status_code == 401


def test_list_is_newest_first_with_pins_and_cursor(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    ids = _seed(e)
    e.login()
    repo.pin_conversation(e.board.conn, e.owner.id, ids[0])
    r = e.client.get("/api/v1/projects/demo/conversations", params={"member": "api", "limit": 2})
    assert r.status_code == 200
    body = r.json()
    assert [c["id"] for c in body["items"]] == [ids[0], ids[2]]  # the pin first (FR-004)
    assert body["next_cursor"]
    more = e.client.get(
        "/api/v1/projects/demo/conversations",
        params={"member": "api", "limit": 2, "cursor": body["next_cursor"]},
    ).json()
    assert [c["id"] for c in more["items"]] == [ids[1]] and more["next_cursor"] is None
    assert body["items"][0]["pinned"] is True
    item = body["items"][0]
    for key in ("title", "member", "state", "start_mode", "origin", "created_at",
                "last_activity_at", "former_member", "running", "pruned"):  # fmt: skip
        assert key in item
    # Pins are per viewer.
    e.client.post("/api/v1/auth/logout", headers={"x-rubban-csrf": e.login()})
    e.login("brother")
    other = e.client.get("/api/v1/projects/demo/conversations", params={"member": "api"}).json()
    assert not any(c["pinned"] for c in other["items"])


def test_former_members_are_flagged_never_hidden(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    gone = repo.create_conversation(
        e.board.conn, workspace="demo", member="retired", folder="/w/retired", state="stopped"
    )
    e.login()
    items = e.client.get("/api/v1/projects/demo/conversations").json()["items"]
    flagged = {c["id"]: c["former_member"] for c in items}
    assert flagged[gone] is True


def test_unknown_project_conversation_and_cursor(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    e.login()
    assert e.client.get("/api/v1/projects/nope/conversations").status_code == 404
    assert e.client.get("/api/v1/conversations/nope").status_code == 404
    r = e.client.get("/api/v1/projects/demo/conversations", params={"cursor": "garbage"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_cursor"


def test_one_conversation_with_its_record_and_older_pages(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e = make_env(locs, tmp_path)
    cid = _seed(e, 1)[0]
    for i in range(205):
        repo.add_conversation_message(
            e.board.conn, conversation_id=cid, author="agent", text=f"m{i}",
            created_at=f"2026-10-01T10:{i // 60:02d}:{i % 60:02d}.000+00:00",
            max_age_days=None, max_messages=None,
        )  # fmt: skip
    e.login()
    r = e.client.get(f"/api/v1/conversations/{cid}")
    assert r.status_code == 200
    body = r.json()
    assert body["conversation"]["id"] == cid
    texts = [m["text"] for m in body["record"]["messages"]]
    assert len(texts) == 200 and texts[-1] == "m204" and texts[0] == "m5"
    older = e.client.get(
        f"/api/v1/conversations/{cid}", params={"before": body["record"]["before"]}
    )
    assert [m["text"] for m in older.json()["record"]["messages"]] == ["m0", "m1", "m2", "m3", "m4"]
    assert body["conversation"]["pruned"] is False


def test_the_record_says_when_retention_shortened_it(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    cid = _seed(e, 1)[0]
    repo.add_conversation_message(
        e.board.conn, conversation_id=cid, author="agent", text="ancient",
        created_at="2000-01-01T00:00:00.000+00:00", max_age_days=None, max_messages=None,
    )  # fmt: skip
    e.login()
    body = e.client.get(f"/api/v1/conversations/{cid}").json()
    assert body["record"]["messages"] == [] and body["conversation"]["pruned"] is True
    first = body["conversation"]["pruned_at"]
    assert isinstance(first, str)
    import time

    time.sleep(0.01)  # a later sweep that removes more rows moves pruned_at (Codex final-10)
    repo.add_conversation_message(
        e.board.conn, conversation_id=cid, author="agent", text="also old",
        created_at="2000-01-02T00:00:00.000+00:00", max_age_days=None, max_messages=None,
    )  # fmt: skip
    again = e.client.get(f"/api/v1/conversations/{cid}").json()["conversation"]
    assert again["pruned_at"] not in (None, first)
    listed = e.client.get("/api/v1/projects/demo/conversations").json()["items"]
    assert next(i for i in listed if i["id"] == cid)["pruned_at"] == again["pruned_at"]


def test_the_live_thread_shows_only_the_current_conversation(
    locs: paths.Locations, tmp_path: Path
) -> None:
    """The member's live thread never mixes in past conversations; clearing it clears only
    the current one (board agent report, G003; FR-003, FR-035)."""
    e = make_env(locs, tmp_path)
    past = _seed(e, 1)[0]
    keep = {"max_age_days": None, "max_messages": None}
    repo.add_conversation_message(
        e.board.conn, conversation_id=past, author="agent", text="from yesterday", **keep
    )
    now = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder="/w/api")
    repo.link_launch(e.board.conn, e.launch_id, now, "s-now")
    repo.add_conversation_message(
        e.board.conn, conversation_id=now, author="agent", text="from today", **keep
    )
    csrf = e.login()
    texts = [m["text"] for m in e.client.get("/api/v1/threads/api").json()["messages"]]
    assert texts == ["from today"]
    e.client.delete("/api/v1/threads/api", headers={"x-rubban-csrf": csrf})
    assert repo.conversation_messages(e.board.conn, now).messages == []
    kept = repo.conversation_messages(e.board.conn, past).messages
    assert [m.text for m in kept] == ["from yesterday"]


def test_state_carries_its_source_and_time(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    cid = _seed(e, 1)[0]
    repo.add_lifecycle_event(
        e.board.conn, cid, "stopped", "cli", at="2026-10-02T10:00:00.000+00:00"
    )
    e.login()
    item = e.client.get(f"/api/v1/conversations/{cid}").json()["conversation"]
    assert (item["state_source"], item["state_at"]) == ("cli", "2026-10-02T10:00:00.000+00:00")


def test_running_and_pinned_lead_every_page(locs: paths.Locations, tmp_path: Path) -> None:
    """Codex review G003 (FR-004): an old running or pinned conversation is never pushed to a
    later page by newer ones."""
    e = make_env(locs, tmp_path)
    old_running = repo.create_conversation(
        e.board.conn, workspace="demo", member="api", folder="/w/a", state="running",
        at="2026-01-01T00:00:00.000+00:00",
    )  # fmt: skip
    old_pinned = repo.create_conversation(
        e.board.conn, workspace="demo", member="api", folder="/w/b", state="stopped",
        at="2026-01-02T00:00:00.000+00:00",
    )  # fmt: skip
    for i in range(60):
        at = f"2026-10-{1 + i % 28:02d}T10:00:00.000+00:00"
        repo.create_conversation(
            e.board.conn, workspace="demo", member="api", folder="/w/c", state="stopped", at=at
        )
    repo.pin_conversation(e.board.conn, e.owner.id, old_pinned)
    e.login()
    first = e.client.get("/api/v1/projects/demo/conversations").json()
    assert [c["id"] for c in first["items"][:2]] == [old_running, old_pinned]
    rest = e.client.get("/api/v1/projects/demo/conversations",
                        params={"cursor": first["next_cursor"]}).json()["items"]  # fmt: skip
    ids = [c["id"] for c in first["items"]] + [c["id"] for c in rest]
    assert len(ids) == len(set(ids)) == 62  # every conversation exactly once


def test_a_clear_is_not_evidence_of_state(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    cid = _seed(e, 1)[0]
    repo.add_lifecycle_event(
        e.board.conn, cid, "stopped", "tmux", at="2026-10-02T10:00:00.000+00:00"
    )
    repo.add_lifecycle_event(
        e.board.conn, cid, "cleared", "board", at="2026-10-03T10:00:00.000+00:00"
    )
    e.login()
    item = e.client.get(f"/api/v1/conversations/{cid}").json()["conversation"]
    assert (item["state_source"], item["state_at"]) == ("tmux", "2026-10-02T10:00:00.000+00:00")


def test_the_live_thread_says_when_retention_shortened_it(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e = make_env(locs, tmp_path)
    cid = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder="/w/api")
    repo.link_launch(e.board.conn, e.launch_id, cid, "s-live")
    e.board.conn.execute("UPDATE conversation SET pruned_at = '2026-10-01' WHERE id = ?", (cid,))
    e.login()
    body = e.client.get("/api/v1/threads/api").json()
    assert body["pruned"] is True and body["conversation"] == cid


def test_latest_replies_need_sign_in_skip_archived(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    assert e.client.get("/api/v1/replies?project=demo").status_code == 401
    cid = _seed(e, 1)[0]
    repo.link_launch(e.board.conn, e.launch_id, cid, "s-r")
    add = {"workspace": "demo", "launch_id": e.launch_id, "thread": "api"}
    repo.add_room_message(e.board.conn, author="agent", text="older", **add)
    repo.add_room_message(e.board.conn, author="agent", text="x" * 500 + "\n[[title: Mine]]", **add)
    repo.add_room_message(e.board.conn, author="user", text="my question", **add)
    e.login()
    query = "project=demo&project=nope&project=../demo"
    items = e.client.get(f"/api/v1/replies?{query}").json()["items"]
    assert [i["id"] for i in items] == [cid]
    assert items[0]["reply"]["text"] == "x" * 200  # its newest reply, cut; never the user's words
    e.board.conn.execute("UPDATE conversation SET state = 'archived' WHERE id = ?", (cid,))
    assert e.client.get("/api/v1/replies?project=demo").json()["items"] == []


# --- US4: rename, archive, pin, clear, timeline (T062, T064) ---


def test_rename_archive_pin_and_their_refusals(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    cid = _seed(e, 1)[0]
    csrf = e.login()
    h = {"x-rubban-csrf": csrf}
    r = e.client.patch(
        f"/api/v1/conversations/{cid}", json={"title": "  Checkout flow  "}, headers=h
    )
    assert r.status_code == 200 and r.json()["conversation"]["title"] == "Checkout flow"
    for bad in ("x" * 201, "line\x07bell", "   "):
        r = e.client.patch(f"/api/v1/conversations/{cid}", json={"title": bad}, headers=h)
        assert (r.status_code, r.json()["error"]["code"]) == (400, "bad_title"), bad
    assert e.client.put(f"/api/v1/conversations/{cid}/pin", headers=h).json()["conversation"][
        "pinned"] is True  # fmt: skip
    r = e.client.patch(f"/api/v1/conversations/{cid}", json={"archived": True}, headers=h)
    assert r.json()["conversation"]["state"] == "archived"
    listed = e.client.get("/api/v1/projects/demo/conversations").json()["items"]
    assert cid not in [c["id"] for c in listed]  # hidden unless the Archived filter is on
    shown = e.client.get("/api/v1/projects/demo/conversations", params={"archived": "1"}).json()
    assert cid in [c["id"] for c in shown["items"]]
    running = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder="/w")
    r = e.client.patch(f"/api/v1/conversations/{running}", json={"archived": True}, headers=h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "running")  # FR-034
    kinds = [
        x["kind"] for x in e.client.get(f"/api/v1/conversations/{cid}/timeline").json()["events"]
    ]
    assert kinds == ["renamed", "archived"]


def test_the_timeline_never_carries_content(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    cid = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder="/w")
    repo.link_launch(e.board.conn, e.launch_id, cid, "s-t")
    repo.add_observation(e.board.conn, launch_id=e.launch_id, source="hook:PreToolUse",
                         kind="tool_started", detail={"tool_name": "Bash"},
                         claude_session_id="s-t")  # fmt: skip
    repo.add_observation(e.board.conn, launch_id=e.launch_id, source="hook:Stop",
                         kind="turn_ended", claude_session_id="other-session")  # fmt: skip
    e.login()
    events = e.client.get(f"/api/v1/conversations/{cid}/timeline").json()["events"]
    assert [x["kind"] for x in events] == ["tool_started"]  # another session's event stays out
    assert set(events[0]) == {"at", "kind", "source", "detail"}
    assert events[0]["detail"] == {"tool_name": "Bash"}


def test_a_refused_patch_changes_nothing(locs: paths.Locations, tmp_path: Path) -> None:
    """Codex G006-7: rename + archive on a running conversation is refused as a whole."""
    e = make_env(locs, tmp_path)
    running = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder="/w",
                                       title="Before", title_source="user")  # fmt: skip
    h = {"x-rubban-csrf": e.login()}
    r = e.client.patch(f"/api/v1/conversations/{running}",
                       json={"title": "After", "archived": True}, headers=h)  # fmt: skip
    assert (r.status_code, r.json()["error"]["code"]) == (409, "running")
    c = repo.get_conversation(e.board.conn, running)
    assert c is not None and c.title == "Before" and c.state == "running"
    r = e.client.patch(f"/api/v1/conversations/{running}",
                       json={"title": "After", "archived": "yes"}, headers=h)  # fmt: skip
    assert r.status_code == 400 and repo.get_conversation(e.board.conn, running).title == "Before"  # type: ignore[union-attr]


# --- 004 US4: files named in replies (research P3, P5) -----------------------------------------

KEEP = {"max_age_days": None, "max_messages": None}
FILE_HEADERS = {
    "x-content-type-options": "nosniff",
    "cache-control": "no-store",
    "content-security-policy": "default-src 'none'; img-src 'self'; media-src 'self'; sandbox",
}
LOOPBACK = ("127.0.0.1", 50000)


def png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))  # fmt: skip


def _member(tmp_path: Path) -> Path:
    member = tmp_path / "ws" / "api"
    (member / "out").mkdir(parents=True, exist_ok=True)
    (member / "notes").mkdir(exist_ok=True)
    (member / "sub").mkdir(exist_ok=True)
    (member / "out" / "promo.png").write_bytes(png())
    (member / "notes" / "summary.txt").write_text("a summary\n")
    (member / "notes" / "with space.txt").write_text("spaced\n")
    (member / "ملف عربي.txt").write_text("نص\n")
    (member / "sub" / "file.txt").write_text("inside\n")
    (tmp_path / "outside.txt").write_text("SECRET-OUTSIDE\n")
    return member


def _files_env(
    locs: paths.Locations, tmp_path: Path, service: cfg.Service | None = None,
    worktree: str | None = None, client: tuple[str, int] | None = None,
) -> tuple[Env, str, Path]:  # fmt: skip
    e = make_env(locs, tmp_path, service)
    if client is not None:
        e.client = TestClient(create_app(e.board), base_url="http://testserver", client=client)
    member = _member(tmp_path)
    cid = repo.create_conversation(
        e.board.conn, workspace="demo", member="api", folder=str(member), worktree=worktree
    )
    repo.link_launch(e.board.conn, e.launch_id, cid, "s-files")
    return e, cid, member


def _reply(e: Env, cid: str, text: str, author: str = "agent") -> None:
    repo.add_conversation_message(
        e.board.conn, conversation_id=cid, author=author, text=text, **KEEP
    )


def _get(e: Env, cid: str, path: str, **params: str):  # type: ignore[no-untyped-def]
    return e.client.get("/api/v1/files", params={"conversation": cid, "path": path, **params})


def _headers_ok(r) -> None:  # type: ignore[no-untyped-def]
    for k, v in FILE_HEADERS.items():
        assert r.headers.get(k) == v, (r.status_code, k, r.headers.get(k))


def test_files_are_detected_in_agent_replies_only(locs: paths.Locations, tmp_path: Path) -> None:
    e, cid, member = _files_env(locs, tmp_path)
    text = (
        "Made `out/promo.png` and notes/summary.txt. Also “notes/with space.txt” and"
        " `ملف عربي.txt`, again out/promo.png, (sub/file.txt). Outside: ../outside.txt,"
        f" missing.png, /etc/hosts and `{member / 'notes' / 'summary.txt'}`."
    )
    _reply(e, cid, text)
    _reply(e, cid, "see out/promo.png", author="user")
    e.login()
    msgs = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"]
    agent, user = msgs
    assert "files" not in user  # a user's own message gets no chips
    assert agent["text"] == text  # never altered
    by_rel = {f["rel"]: f for f in agent["files"]}
    assert list(by_rel) == [
        "out/promo.png", "notes/summary.txt", "notes/with space.txt", "ملف عربي.txt",
        "sub/file.txt",
    ]  # fmt: skip
    assert by_rel["out/promo.png"] == {
        "path": "out/promo.png",
        "rel": "out/promo.png",
        "size": len(png()),
        "kind": "image",
    }
    assert by_rel["notes/summary.txt"]["kind"] == "text"
    assert by_rel["sub/file.txt"]["path"] == "sub/file.txt"  # trimmed of "),"
    # The live thread carries them too.
    thread = e.client.get("/api/v1/threads/api").json()["messages"]
    assert [f["rel"] for f in thread[0]["files"]] == list(by_rel)


def test_detection_caps_candidates_per_reply(locs: paths.Locations, tmp_path: Path) -> None:
    e, cid, member = _files_env(locs, tmp_path)
    for i in range(25):
        (member / f"f{i:02d}.txt").write_text("x")
    _reply(e, cid, " ".join(f"f{i:02d}.txt" for i in range(25)))
    e.login()
    msg = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"][0]
    assert [f["rel"] for f in msg["files"]] == [
        f"f{i:02d}.txt" for i in range(files.MAX_CANDIDATES)
    ]


def test_two_hundred_messages_stay_within_the_walk_cap(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    e, cid, _member_dir = _files_env(locs, tmp_path)
    for i in range(200):
        _reply(e, cid, f"`out/promo.png` and `notes/summary.txt` ({i})")
    walks = 0
    real = files.walk

    def counting(top: files.Root, parts: list[str]) -> int:
        nonlocal walks
        walks += 1
        return real(top, parts)

    monkeypatch.setattr(files, "walk", counting)
    e.login()
    msgs = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"]
    assert len(msgs) == 200 and walks <= files.MAX_WALKS
    assert len(msgs[-1]["files"]) == 2  # the newest replies get theirs first
    assert sum(len(m["files"]) for m in msgs) == files.MAX_WALKS


def test_no_files_without_a_recorded_folder(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    _member(tmp_path)
    cid = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder=None)
    _reply(e, cid, "`out/promo.png`")
    e.login()
    msg = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"][0]
    assert msg["files"] == []
    r = _get(e, cid, "out/promo.png")
    assert r.status_code == 404


def test_a_file_is_served_with_its_type_and_the_security_headers(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e, cid, _member_dir = _files_env(locs, tmp_path)
    e.login()
    r = _get(e, cid, "out/promo.png")
    assert r.status_code == 200 and r.content == png()
    assert r.headers["content-type"] == "image/png"
    assert r.headers["content-disposition"].startswith("inline")
    assert r.headers["accept-ranges"] == "bytes"
    _headers_ok(r)
    r = _get(e, cid, "out/promo.png", download="1")
    assert (
        r.headers["content-disposition"]
        == "attachment; filename=\"promo.png\"; filename*=UTF-8''promo.png"
    )
    r = _get(e, cid, "notes/summary.txt")
    assert r.headers["content-type"] == "text/plain; charset=utf-8"


def _crafted(tmp_path: Path, member: Path) -> list[str]:
    (member / "link").symlink_to(tmp_path / "outside.txt")
    (member / "linkdir").symlink_to(tmp_path)
    (member / ".env").write_text("TOKEN=x")
    (member / ".git").mkdir()
    (member / ".git" / "config").write_text("[core]")
    (member / "sub" / ".hidden").write_text("h")
    (member / ".claude").mkdir()
    (member / ".claude" / "settings.json").write_text("{}")
    (member / ".ssh").mkdir()
    (member / ".ssh" / "id_rsa").write_text("k")
    for name in ("key.pem", "server.key", "id_rsa", "id_ed25519.pub"):
        (member / name).write_text("k")
    (member / "dir.txt").mkdir()
    sibling = tmp_path / "ws" / "api2"
    sibling.mkdir()
    (sibling / "secret.txt").write_text("s")
    m = str(member)
    return [
        "../outside.txt", "../../outside.txt", "./../outside.txt", "sub/../../outside.txt",
        "sub/./../../outside.txt", "sub/../sub/file.txt", "..", "...", ".", "", "/",
        "/etc/passwd", "/etc/hosts", "/dev/null", "/dev/zero", str(tmp_path / "outside.txt"),
        f"{m}/../outside.txt", f"{m}2/secret.txt", "../api2/secret.txt", "link", "link/",
        "linkdir", "linkdir/outside.txt", "linkdir/ws/api/sub/file.txt", f"{m}/link",
        f"{m}/linkdir/outside.txt", ".env", f"{m}/.env", ".git/config", "sub/.hidden",
        ".claude/settings.json", ".ssh/id_rsa", "key.pem", "server.key", "id_rsa",
        "id_ed25519.pub", "out/promo.png/x", "dir.txt", "sub", "out/", "sub/file.txt/",
        "missing.png", "sub/missing.txt", "%2e%2e/outside.txt", "..%2foutside.txt",
        "sub\\..\\..\\outside.txt", "~/.ssh/id_rsa", "x" * 5000 + ".txt",
        "sub/file.txt\x00.png", "out/promo.png\n",
    ]  # fmt: skip


def test_fifty_crafted_paths_are_refused_without_echoing_them(
    locs: paths.Locations, tmp_path: Path
) -> None:
    """SC-003: every refusal is the same 404, with no path in the answer."""
    e, cid, member = _files_env(locs, tmp_path)
    crafted = _crafted(tmp_path, member)
    assert len(crafted) == 50
    e.login()
    for p in crafted:
        for extra in ({}, {"preview": "1"}, {"download": "1"}):
            r = _get(e, cid, p, **extra)
            assert r.status_code == 404, (p, extra, r.status_code)
            assert r.json() == {"error": {"code": "not_found", "params": {}}}
            assert "outside" not in r.text and str(tmp_path) not in r.text
            _headers_ok(r)
    # None of them is ever a chip either.
    _reply(e, cid, " ".join(f"`{p}`" for p in crafted if "`" not in p))
    msg = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"][0]
    assert msg["files"] == []


def test_unknown_conversation_and_missing_parameters_are_not_found(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e, cid, _m = _files_env(locs, tmp_path)
    e.login()
    for params in ({}, {"conversation": cid}, {"path": "out/promo.png"},
                   {"conversation": "nope", "path": "out/promo.png"}):  # fmt: skip
        r = e.client.get("/api/v1/files", params=params)
        assert r.status_code == 404, params
        _headers_ok(r)
    r = _get(e, cid, "notes/summary.txt", preview="1", download="1")
    assert r.status_code == 400
    _headers_ok(r)


def test_credentials_are_refused_with_the_root_set_to_a_fake_home(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5.4: however the root is set, the user's Claude config, keychains and keys stay out."""
    e, cid, member = _files_env(locs, tmp_path)
    monkeypatch.setenv("HOME", str(member))
    (member / "Library" / "Keychains").mkdir(parents=True)
    (member / "Library" / "Keychains" / "login.keychain-db").write_text("k")
    (member / "Library" / "notes.txt").write_text("fine")
    (member / "cfg").mkdir()
    (member / "cfg" / "settings.json").write_text("{}")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(member / "cfg"))
    e.login()
    keychain = "Library/Keychains/login.keychain-db"
    for p in (keychain, f"{member}/{keychain}", "cfg/settings.json", ".ssh/id_rsa",
              ".claude/x.json"):  # fmt: skip
        assert _get(e, cid, p).status_code == 404, p
    assert _get(e, cid, "Library/notes.txt").status_code == 200
    _reply(e, cid, "`Library/Keychains/login.keychain-db` `cfg/settings.json` `Library/notes.txt`")
    msg = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"][0]
    assert [f["rel"] for f in msg["files"]] == ["Library/notes.txt"]


def test_a_fifo_never_blocks(locs: paths.Locations, tmp_path: Path) -> None:
    """A blocked open cannot be interrupted by a test timeout, so it is first tried on a thread
    with a bounded wait: a regression fails here instead of hanging the suite."""
    import threading

    e, cid, member = _files_env(locs, tmp_path)
    os.mkfifo(member / "pipe.txt")
    outcome: list[str] = []

    def attempt() -> None:
        try:
            files.open_file(member, "pipe.txt").close()
            outcome.append("opened")
        except files.NotFoundError:
            outcome.append("refused")

    t = threading.Thread(target=attempt, daemon=True)
    t.start()
    t.join(5)
    if t.is_alive():
        with (member / "pipe.txt").open("wb"):  # release the blocked reader
            pass
        pytest.fail("opening a FIFO blocked")
    assert outcome == ["refused"]
    e.login()
    assert _get(e, cid, "pipe.txt").status_code == 404
    _reply(e, cid, "`pipe.txt`")
    msg = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"][0]
    assert msg["files"] == []


def test_a_parent_swapped_for_a_symlink_after_detection_is_refused(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e, cid, member = _files_env(locs, tmp_path)
    _reply(e, cid, "`sub/file.txt`")
    e.login()
    msg = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"][0]
    assert [f["rel"] for f in msg["files"]] == ["sub/file.txt"]
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "file.txt").write_text("SECRET-ELSEWHERE")
    (member / "sub").rename(member / "sub-real")
    (member / "sub").symlink_to(elsewhere)
    r = _get(e, cid, "sub/file.txt")
    assert r.status_code == 404 and "SECRET" not in r.text


def test_a_deleted_file_is_not_found(locs: paths.Locations, tmp_path: Path) -> None:
    e, cid, member = _files_env(locs, tmp_path)
    e.login()
    assert _get(e, cid, "notes/summary.txt").status_code == 200
    (member / "notes" / "summary.txt").unlink()
    assert _get(e, cid, "notes/summary.txt").status_code == 404


@pytest.mark.parametrize(
    ("header", "status", "body", "content_range"),
    [
        ("bytes=0-99", 206, (0, 100), "bytes 0-99/1000"),
        ("bytes=900-", 206, (900, 1000), "bytes 900-999/1000"),
        ("bytes=-10", 206, (990, 1000), "bytes 990-999/1000"),
        ("bytes=-5000", 206, (0, 1000), "bytes 0-999/1000"),
        ("bytes=990-5000", 206, (990, 1000), "bytes 990-999/1000"),
        ("bytes=999-999", 206, (999, 1000), "bytes 999-999/1000"),
        ("bytes=1000-", 416, None, "bytes */1000"),
        ("bytes=5000-6000", 416, None, "bytes */1000"),
        ("bytes=-0", 416, None, "bytes */1000"),
        ("bytes=0-1,5-6", 200, (0, 1000), None),
        ("items=0-1", 200, (0, 1000), None),
        ("bytes=5-2", 200, (0, 1000), None),
        ("bytes=abc", 200, (0, 1000), None),
        ("bytes=-", 200, (0, 1000), None),
        ("bytes=" + "9" * 21 + "-", 200, (0, 1000), None),
        ("bytes=" + "0" * 20 + "-", 206, (0, 1000), "bytes 0-999/1000"),
    ],
)
def test_range_grammar(
    locs: paths.Locations, tmp_path: Path, header: str, status: int,
    body: tuple[int, int] | None, content_range: str | None,
) -> None:  # fmt: skip
    e, cid, member = _files_env(locs, tmp_path)
    data = bytes(i % 251 for i in range(1000))
    (member / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypisom" + data[12:])
    data = (member / "clip.mp4").read_bytes()
    e.login()
    r = e.client.get(
        "/api/v1/files", params={"conversation": cid, "path": "clip.mp4"},
        headers={"range": header},
    )  # fmt: skip
    assert r.status_code == status, header
    _headers_ok(r)
    assert r.headers.get("content-range") == content_range
    if body is not None:
        assert r.content == data[body[0] : body[1]]
        assert r.headers["content-length"] == str(body[1] - body[0])
        assert r.headers["accept-ranges"] == "bytes"


def test_an_empty_file_with_a_range_is_unsatisfiable(locs: paths.Locations, tmp_path: Path) -> None:
    e, cid, member = _files_env(locs, tmp_path)
    (member / "empty.txt").write_bytes(b"")
    e.login()
    r = e.client.get("/api/v1/files", params={"conversation": cid, "path": "empty.txt"},
                     headers={"range": "bytes=0-"})  # fmt: skip
    assert r.status_code == 416 and r.headers["content-range"] == "bytes */0"
    assert _get(e, cid, "empty.txt").status_code == 200


MAGIC = [
    ("a.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 20, "image/jpeg", "image"),
    ("a.gif", b"GIF89a" + b"\x00" * 20, "image/gif", "image"),
    ("a.webp", b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 8, "image/webp", "image"),
    ("a.avif", b"\x00\x00\x00\x1cftypavif" + b"\x00" * 16, "image/avif", "image"),
    ("a.mov", b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 16, "video/quicktime", "video"),
    ("a.webm", b"\x1a\x45\xdf\xa3" + b"\x00" * 20, "video/webm", "video"),
    ("a.mp3", b"ID3\x04" + b"\x00" * 20, "audio/mpeg", "audio"),
    ("b.mp3", b"\xff\xfb\x90\x00" + b"\x00" * 20, "audio/mpeg", "audio"),
    ("a.wav", b"RIFF\x10\x00\x00\x00WAVEfmt " + b"\x00" * 8, "audio/wav", "audio"),
    ("a.ogg", b"OggS\x00" + b"\x00" * 20, "audio/ogg", "audio"),
    ("a.pdf", b"%PDF-1.7\n" + b"\x00" * 20, "application/pdf", "pdf"),
    ("png.bin", png(), "image/png", "image"),  # magic bytes decide, not the name
    ("a.md", "# عنوان\n".encode(), "text/plain; charset=utf-8", "text"),
]
ATTACH = [
    ("fake.png", b"<html><script>alert(1)</script></html>"),
    ("bom.txt", "\ufeffutf-16".encode("utf-16-le")),  # FF FE: not an MPEG frame
    ("a.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'),
    ("a.html", b"<!doctype html><script>alert(1)</script>"),
    ("nul.txt", b"text\x00more"),
    ("bad.txt", b"\xff\xfe\xfa not utf-8"),
    ("a.zip", b"PK\x03\x04" + b"\x00" * 20),
    ("run.command", b"#!/bin/sh\necho hi\n"),
]


@pytest.mark.parametrize(("name", "data", "media", "kind"), MAGIC)
def test_inline_types_come_from_magic_bytes(
    locs: paths.Locations, tmp_path: Path, name: str, data: bytes, media: str, kind: str
) -> None:
    e, cid, member = _files_env(locs, tmp_path)
    (member / name).write_bytes(data)
    e.login()
    r = _get(e, cid, name)
    assert r.status_code == 200 and r.headers["content-type"] == media
    assert r.headers["content-disposition"].startswith("inline")
    _reply(e, cid, f"`{name}`")
    msg = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"][0]
    assert msg["files"][0]["kind"] == kind


@pytest.mark.parametrize(("name", "data"), ATTACH)
def test_disguised_and_active_content_is_an_attachment(
    locs: paths.Locations, tmp_path: Path, name: str, data: bytes
) -> None:
    e, cid, member = _files_env(locs, tmp_path)
    (member / name).write_bytes(data)
    e.login()
    r = _get(e, cid, name)
    assert r.status_code == 200 and r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"].startswith("attachment;")
    _headers_ok(r)
    assert _get(e, cid, name, preview="1").status_code == 409


def test_text_rule_keeps_a_split_character_at_the_cap(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e, cid, member = _files_env(locs, tmp_path)
    cap = files.PREVIEW_MAX
    data = b"a" * (cap - 1) + "é".encode() + b"tail"  # é straddles the 1 MB boundary
    (member / "long.log").write_bytes(data)
    e.login()
    r = _get(e, cid, "long.log")
    assert r.headers["content-type"] == "text/plain; charset=utf-8"
    p = _get(e, cid, "long.log", preview="1")
    assert p.status_code == 200
    _headers_ok(p)
    body = p.json()
    assert body == {"text": "a" * (cap - 1), "truncated": True}
    small = _get(e, cid, "notes/summary.txt", preview="1").json()
    assert small == {"text": "a summary\n", "truncated": False}


def test_filenames_are_rfc5987_with_controls_and_arabic(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e, cid, member = _files_env(locs, tmp_path)
    (member / 'a\x01b"c.txt').write_text("x")
    e.login()
    r = _get(e, cid, 'a\x01b"c.txt', download="1")
    assert r.status_code == 200
    cd = r.headers["content-disposition"]
    assert cd == "attachment; filename=\"a_b_c.txt\"; filename*=UTF-8''a%01b%22c.txt"
    r = _get(e, cid, "ملف عربي.txt", download="1")
    assert "filename*=UTF-8''%D9%85%D9%84%D9%81%20" in r.headers["content-disposition"]


def test_signed_out_and_cross_project_requests_are_refused(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import rubban.service.app as app_mod
    from rubban.service import authz

    e, cid, _m = _files_env(locs, tmp_path)
    r = _get(e, cid, "out/promo.png")
    assert r.status_code == 401
    _headers_ok(r)
    csrf = e.login()
    asked: list[tuple[str, str | None]] = []

    def only_other(user: object, action: authz.Action, target: str | None = None) -> bool:
        asked.append((action.value, target))
        return target != "demo"

    monkeypatch.setattr(app_mod, "authorize", only_other)
    r = _get(e, cid, "out/promo.png")
    assert r.status_code == 403 and asked == [("board.read", "demo")]
    _headers_ok(r)
    asked.clear()
    r = e.client.post("/api/v1/files/open", json={"conversation": cid, "path": "out/promo.png"},
                      headers={"x-rubban-csrf": csrf})  # fmt: skip
    assert r.status_code == 403 and asked == [("session.type", "demo")]


def test_a_two_gigabyte_sparse_file_streams_in_bounded_memory(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e, cid, member = _files_env(locs, tmp_path)
    size = 2 * 1024**3
    with (member / "big.mp4").open("wb") as f:
        f.write(b"\x00\x00\x00\x18ftypisom")
        f.truncate(size)
    e.login()
    r = e.client.get("/api/v1/files", params={"conversation": cid, "path": "big.mp4"},
                     headers={"range": f"bytes={size - 100}-"})  # fmt: skip
    assert r.status_code == 206 and len(r.content) == 100
    assert r.headers["content-range"] == f"bytes {size - 100}-{size - 1}/{size}"
    opened = files.open_file(member, "big.mp4")
    assert opened.size == size
    tracemalloc.start()
    total = 0
    try:
        for chunk in files.chunks(opened.fd, 0, size):
            total += len(chunk)
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert total == size and peak < 4 * 1024 * 1024
    with pytest.raises(OSError):
        os.fstat(opened.fd)  # closed once streamed


def test_a_worktree_conversation_serves_from_its_copy(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e, cid, member = _files_env(locs, tmp_path, worktree="feat")
    copy = member / ".claude" / "worktrees" / "feat"
    (copy / "out").mkdir(parents=True)
    (copy / "out" / "copy.txt").write_text("from the copy")
    _reply(e, cid, "`out/copy.txt` and `notes/summary.txt`")
    e.login()
    msg = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"][0]
    assert [f["rel"] for f in msg["files"]] == ["out/copy.txt"]  # the member's own is not it
    assert _get(e, cid, "out/copy.txt").text == "from the copy"
    assert _get(e, cid, "notes/summary.txt").status_code == 404


def test_a_reply_keeps_its_own_conversations_root(locs: paths.Locations, tmp_path: Path) -> None:
    """P5.10: a worktree reply after another conversation of the member became current."""
    e, old, member = _files_env(locs, tmp_path, worktree="feat")
    copy = member / ".claude" / "worktrees" / "feat"
    copy.mkdir(parents=True)
    (copy / "only-in-copy.txt").write_text("c")
    _reply(e, old, "`only-in-copy.txt`")
    new = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder=str(member))
    repo.link_launch(e.board.conn, e.launch_id, new, "s-new")
    _reply(e, new, "`only-in-copy.txt` `sub/file.txt`")
    e.login()
    old_msg = e.client.get(f"/api/v1/conversations/{old}").json()["record"]["messages"][0]
    assert [f["rel"] for f in old_msg["files"]] == ["only-in-copy.txt"]
    new_msg = e.client.get(f"/api/v1/conversations/{new}").json()["record"]["messages"][0]
    assert [f["rel"] for f in new_msg["files"]] == ["sub/file.txt"]
    assert _get(e, old, "only-in-copy.txt").status_code == 200
    assert _get(e, new, "only-in-copy.txt").status_code == 404


def _open_env(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, on: bool = True,
    peer: tuple[str, int] = LOOPBACK, trusted: tuple[str, ...] = (),
) -> tuple[Env, str, Path, list[list[str]]]:  # fmt: skip
    service = cfg.Service.model_validate(
        {"board": {"open_locally": on}, "trusted_proxies": list(trusted)}
    )
    e, cid, member = _files_env(locs, tmp_path, service, client=peer)
    ran: list[list[str]] = []

    def fake_run(argv: list[str], **kw: object) -> object:
        assert kw.get("shell") in (None, False) and kw.get("timeout")
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(files.subprocess, "run", fake_run)
    return e, cid, member, ran


def _open(e: Env, cid: str, path: str, csrf: str):  # type: ignore[no-untyped-def]
    return e.client.post("/api/v1/files/open", json={"conversation": cid, "path": path},
                         headers={"x-rubban-csrf": csrf})  # fmt: skip


def test_open_locally_refuses_a_stale_version(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex P2: ``v`` names the version the board shows, as on GET /files: a file changed
    since is 409 ``stale_version`` and not opened; a bad token is 400; without ``v`` it opens."""
    from rubban.service import workbench_files as wb

    e, cid, member, ran = _open_env(locs, tmp_path, monkeypatch)
    promo = member / "out" / "promo.png"
    st = promo.stat()
    v1 = wb.token(st.st_mtime_ns, st.st_size)
    csrf = e.login()

    def post(body: dict[str, object]):  # type: ignore[no-untyped-def]
        return e.client.post("/api/v1/files/open", json={"conversation": cid, **body},
                             headers={"x-rubban-csrf": csrf})  # fmt: skip

    assert post({"path": "out/promo.png", "v": v1}).status_code == 202 and len(ran) == 1
    promo.write_bytes(png() + b"x")
    os.utime(promo, ns=(st.st_mtime_ns + 10**9, st.st_mtime_ns + 10**9))
    r = post({"path": "out/promo.png", "v": v1})
    assert (r.status_code, r.json()["error"]["code"]) == (409, "stale_version") and len(ran) == 1
    for bad in ("1", "a-b", "1-2-3", 7, None):
        r = post({"path": "out/promo.png", "v": bad})
        assert (r.status_code, r.json()["error"]["code"]) == (400, "bad_request"), bad
    assert len(ran) == 1
    assert post({"path": "out/promo.png"}).status_code == 202 and len(ran) == 2


def test_open_locally_is_off_by_default(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert cfg.Service().board.open_locally is False
    e, cid, _m, ran = _open_env(locs, tmp_path, monkeypatch, on=False)
    csrf = e.login()
    assert e.client.get("/api/v1/me").json()["local"] is False
    r = _open(e, cid, "out/promo.png", csrf)
    assert r.status_code == 403 and r.json()["error"]["code"] == "not_local" and ran == []


def test_open_locally_runs_open_for_a_loopback_viewer(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    e, cid, member, ran = _open_env(locs, tmp_path, monkeypatch)
    csrf = e.login()
    assert e.client.get("/api/v1/me").json()["local"] is True
    r = _open(e, cid, "out/promo.png", csrf)
    assert r.status_code == 202 and r.json() == {"outcome": "opened"}
    assert ran == [hostos.open_argv(os.path.realpath(member / "out" / "promo.png"))]
    r = e.client.post("/api/v1/files/open", json={"conversation": cid, "path": "out/promo.png"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"
    assert _open(e, cid, "../outside.txt", csrf).status_code == 404
    assert _open(e, cid, "missing.png", csrf).status_code == 404
    assert _open(e, cid, "out/promo.png", "x").status_code == 403
    assert len(ran) == 1


@pytest.mark.parametrize(("name", "data"), ATTACH)
def test_open_locally_refuses_kinds_that_could_run(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, data: bytes
) -> None:
    e, cid, member, ran = _open_env(locs, tmp_path, monkeypatch)
    (member / name).write_bytes(data)
    csrf = e.login()
    r = _open(e, cid, name, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_openable" and ran == []


@pytest.mark.parametrize(
    ("peer", "trusted"),
    [(("192.0.2.20", 50000), ()), (("198.51.100.5", 50000), ()), (LOOPBACK, ("127.0.0.1/32",)),
     (("::1", 50000), ("::1/128",)), (("testclient", 50000), ())],
)  # fmt: skip
def test_open_locally_needs_a_raw_loopback_peer_that_is_no_proxy(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    peer: tuple[str, int], trusted: tuple[str, ...],
) -> None:  # fmt: skip
    e, cid, _m, ran = _open_env(locs, tmp_path, monkeypatch, peer=peer, trusted=trusted)
    csrf = e.login()
    assert e.client.get("/api/v1/me").json()["local"] is False
    # A forwarded header never makes a request local.
    r = e.client.post("/api/v1/files/open", json={"conversation": cid, "path": "out/promo.png"},
                      headers={"x-rubban-csrf": csrf, "x-forwarded-for": "127.0.0.1"})  # fmt: skip
    assert r.status_code == 403 and r.json()["error"]["code"] == "not_local" and ran == []


def test_ipv6_loopback_is_local(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    e, _cid, _m, _ran = _open_env(locs, tmp_path, monkeypatch, peer=("::1", 50000))
    e.login()
    assert e.client.get("/api/v1/me").json()["local"] is True


# Media magic under a name that would run, or that says another kind: never handed to open.
MISMATCH = [
    ("payload.command", b"ID3\x04" + b"\x00" * 20),
    ("payload.html", b"GIF89a" + b"\x00" * 20),
    ("payload.app", b"%PDF-1.7\n" + b"\x00" * 20),
    ("payload.sh", png()),
    ("png.bin", png()),
    ("clip.mp3", b"GIF89a" + b"\x00" * 20),
    ("photo.png", b"%PDF-1.7\n" + b"\x00" * 20),
]


@pytest.mark.parametrize(("name", "data"), MISMATCH)
def test_open_locally_needs_an_extension_of_the_sniffed_kind(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, data: bytes
) -> None:
    e, cid, member, ran = _open_env(locs, tmp_path, monkeypatch)
    (member / name).write_bytes(data)
    csrf = e.login()
    r = _open(e, cid, name, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_openable" and ran == []


@pytest.mark.parametrize(("name", "data"), [(n, d) for n, d, _m, _k in MAGIC if n != "png.bin"])
def test_open_locally_opens_each_inline_kind_under_its_own_extension(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, data: bytes
) -> None:
    e, cid, member, ran = _open_env(locs, tmp_path, monkeypatch)
    (member / name).write_bytes(data)
    csrf = e.login()
    assert _open(e, cid, name, csrf).status_code == 202 and len(ran) == 1


@pytest.mark.parametrize(
    "name", ["credentials.json", "token.json", "cert.p12", "cert.PFX", "login.keychain-db",
             "Credentials.JSON", "sub/token.json"],
)  # fmt: skip
def test_more_credential_names_are_refused(
    locs: paths.Locations, tmp_path: Path, name: str
) -> None:
    e, cid, member = _files_env(locs, tmp_path)
    (member / name).write_text("{}")
    e.login()
    assert _get(e, cid, name).status_code == 404
    _reply(e, cid, f"`{name}`")
    msg = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"][0]
    assert msg["files"] == []


def _case_insensitive(path: Path) -> bool:
    return Path(str(path).swapcase()).exists()


def test_protected_folders_are_refused_by_identity_not_spelling(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P5.4: a protected folder reached under another spelling (case, on a case-insensitive
    volume) is still the same folder, and stays out."""
    e, cid, member = _files_env(locs, tmp_path)
    if not _case_insensitive(member):
        pytest.skip("needs a case-insensitive volume")
    monkeypatch.setenv("HOME", str(member))
    (member / "Library" / "Keychains").mkdir(parents=True)
    (member / "Library" / "Keychains" / "notes.txt").write_text("SECRET-KEYCHAIN")
    (member / "Cfg").mkdir()
    (member / "Cfg" / "notes.txt").write_text("SECRET-CONFIG")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(member / "Cfg"))
    e.login()
    variants = [
        "library/keychains/notes.txt",
        "LIBRARY/KEYCHAINS/notes.txt",
        f"{member}/library/keychains/notes.txt",
        "cfg/notes.txt",
        "CFG/notes.txt",
    ]
    for p in variants:
        r = _get(e, cid, p)
        assert r.status_code == 404 and "SECRET" not in r.text, p
    _reply(e, cid, "`library/keychains/notes.txt` `cfg/notes.txt`")
    msg = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"][0]
    assert msg["files"] == []


def test_a_file_with_another_name_is_refused(locs: paths.Locations, tmp_path: Path) -> None:
    """Review: a hard link gives a file outside the folder (a credential file, say) a name
    inside it. A regular file with more than one name is never served, previewed or a chip."""
    e, cid, member = _files_env(locs, tmp_path)
    secret = tmp_path / "secret.txt"
    secret.write_text("SECRET-LINKED")
    os.link(secret, member / "alias.txt")
    (member / "own.txt").write_text("own")
    os.link(member / "own.txt", member / "twin.txt")
    e.login()
    for p in ("alias.txt", "own.txt", "twin.txt"):
        for params in ({}, {"preview": "1"}):
            r = _get(e, cid, p, **params)
            assert r.status_code == 404 and "SECRET" not in r.text, (p, params)
    _reply(e, cid, "`alias.txt` `own.txt` `twin.txt`")
    msg = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"][0]
    assert msg["files"] == []


@pytest.mark.parametrize(
    "text",
    ['{"claudeAiOauth": {"accessToken": "a"}}', '{"\\u0061piKey": 1}',
     "token: sk-ant-" + "A1b2_C3d4-" * 3 + "\n"],
)  # fmt: skip
def test_text_that_looks_like_credentials_is_never_served(
    locs: paths.Locations, tmp_path: Path, text: str
) -> None:
    """Review: Memory's content rule on the files route too. A credential file copied under a
    plain name is refused, raw or as a preview, the one 404; a large JSON file stays shown."""
    e, cid, member = _files_env(locs, tmp_path)
    (member / "notes" / "copied.json").write_text(text)
    (member / "notes" / "lock.json").write_text('{"x": "' + "n" * (files.PREVIEW_MAX + 10) + '"}')
    e.login()
    for params in ({}, {"preview": "1"}, {"download": "1"}):
        r = _get(e, cid, "notes/copied.json", **params)
        assert r.status_code == 404 and "sk-ant" not in r.text and "Token" not in r.text, params
        assert r.json() == {"error": {"code": "not_found", "params": {}}}
    r = _get(e, cid, "notes/lock.json", preview="1")
    assert r.status_code == 200 and r.json()["truncated"] is True


def test_keychains_are_refused_by_name_in_any_case(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Principle I: keychains are refused by name, wherever they are and however they are
    spelled, and no credential folder is ever stat-ed to tell (only names are compared)."""
    e, cid, member = _files_env(locs, tmp_path)
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / "cfg"))
    for folder in ("Keychains", "deep/KeyChains"):
        (member / folder).mkdir(parents=True)
        (member / folder / "notes.txt").write_text("SECRET-KEYCHAIN")
    for name in ("login.keychain-db", "LOGIN.KEYCHAIN-DB", "old.keychain", "Old.KeyChain"):
        (member / "sub" / name).write_text("SECRET-KEYCHAIN")
    (member / "sub" / "fine.txt").write_text("fine")
    looked: list[str] = []
    real_stat, real_lstat = os.stat, os.lstat
    protected = {str(home / d).casefold() for d in (".claude", "cfg", "Library/Keychains",
                                                    ".ssh", ".aws", ".gnupg")}  # fmt: skip

    def spy(real):  # type: ignore[no-untyped-def]
        def look(p, *a, **kw):  # type: ignore[no-untyped-def]
            if isinstance(p, (str, Path)) and os.fspath(p).casefold().rstrip("/") in protected:
                looked.append(os.fspath(p))
            return real(p, *a, **kw)

        return look

    monkeypatch.setattr(os, "stat", spy(real_stat))
    monkeypatch.setattr(os, "lstat", spy(real_lstat))
    e.login()
    refused = ["Keychains/notes.txt", "keychains/notes.txt", "KEYCHAINS/notes.txt",
               "deep/KeyChains/notes.txt", "deep/keychains/notes.txt",
               f"{member}/Keychains/notes.txt", "sub/login.keychain-db",
               "sub/LOGIN.KEYCHAIN-DB", "sub/old.keychain", "sub/Old.KeyChain"]  # fmt: skip
    for p in refused:
        r = _get(e, cid, p)
        assert r.status_code == 404 and "SECRET" not in r.text, p
    assert _get(e, cid, "sub/fine.txt").status_code == 200
    _reply(e, cid, " ".join(f"`{p}`" for p in refused) + " `sub/fine.txt`")
    msg = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"][0]
    assert [f["rel"] for f in msg["files"]] == ["sub/fine.txt"]
    assert looked == []  # no credential folder was looked at


@pytest.mark.parametrize("protected", [".aws", ".gnupg", ".ssh", "Library/Keychains"])
def test_a_root_inside_a_protected_folder_is_refused(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, protected: str
) -> None:
    """However the root is set: the protected folder itself, or a folder below it."""
    e, _cid, _member = _files_env(locs, tmp_path)
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    below = home / protected / "inner"
    below.mkdir(parents=True)
    for d in (home / protected, below):
        (d / "notes.txt").write_text("SECRET-PROTECTED")
    e.login()
    for root in (home / protected, below):
        cid = repo.create_conversation(
            e.board.conn, workspace="demo", member="api", folder=str(root)
        )
        r = _get(e, cid, "notes.txt")
        assert r.status_code == 404 and "SECRET" not in r.text, root


def test_a_root_link_switched_to_a_protected_folder_is_refused(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The root is opened once and that descriptor is checked and walked: a root link pointed at
    a protected folder (spelled in another case) is refused, and switching it between resolving
    and opening never reaches the protected folder."""
    e, _cid, member = _files_env(locs, tmp_path)
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    keys = home / "Library" / "Keychains"
    keys.mkdir(parents=True)
    (keys / "notes.txt").write_text("SECRET-KEYCHAIN")
    (member / "notes.txt").write_text("member notes")
    link = tmp_path / "root-link"
    link.symlink_to(member)
    cid = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder=str(link))
    e.login()
    assert _get(e, cid, "notes.txt").text == "member notes"
    variant = home / "library" / "keychains" if _case_insensitive(keys) else keys
    link.unlink()
    link.symlink_to(variant)
    r = _get(e, cid, "notes.txt")
    assert r.status_code == 404 and "SECRET" not in r.text
    # Switched after it was resolved: whatever is served, it is never the protected folder.
    link.unlink()
    link.symlink_to(member)
    real = os.path.realpath
    swapped: list[bool] = []

    def switching(p: object, *a: object, **kw: object) -> str:
        out = real(p, *a, **kw)  # type: ignore[call-overload]
        if str(p) == str(link) and not swapped:
            swapped.append(True)
            link.unlink()
            link.symlink_to(variant)
        return out  # type: ignore[no-any-return]

    monkeypatch.setattr(os.path, "realpath", switching)
    r = _get(e, cid, "notes.txt")
    monkeypatch.setattr(os.path, "realpath", real)
    assert swapped and "SECRET" not in r.text


def test_file_references_are_found_off_the_event_loop(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """W1: walking a page's references never blocks the loop that also serves hooks: the
    conversation, thread and live routes find them on a worker thread."""
    import asyncio

    e, cid, _member = _files_env(locs, tmp_path)
    _reply(e, cid, "`out/promo.png`")
    on_loop: list[bool] = []
    real = files.references

    def recording(*a: object, **kw: object) -> list[files.FileRef]:
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return real(*a, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(files, "references", recording)
    e.login()
    msgs = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"]
    assert msgs[0]["files"][0]["rel"] == "out/promo.png"
    thread = e.client.get("/api/v1/threads/api").json()["messages"]
    assert thread[0]["files"][0]["rel"] == "out/promo.png"
    with e.client.websocket_connect("/api/v1/live", headers={"origin": "http://testserver"}) as ws:
        first = [ws.receive_json() for _ in range(5)]
    assert first[4]["threads"]["api"][0]["files"][0]["rel"] == "out/promo.png"
    assert len(on_loop) >= 3 and not any(on_loop)


def test_cards_carry_progress(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    for kind, pid, detail in (("session_started", None, {}), ("prompt_submitted", "p", {}),
                              ("tool_started", "p", {"tool_name": "Grep"})):  # fmt: skip
        repo.add_observation(e.board.conn, launch_id=e.launch_id, source=f"hook:{kind}",
                             kind=kind, prompt_id=pid, detail=detail)  # fmt: skip
    e.login()
    c = next(c for c in e.client.get("/api/v1/cards").json()["cards"] if c["id"] == e.launch_id)
    assert c["progress"]["tool"] == "Grep" and c["progress"]["count"] == 1
    assert json.dumps(c["progress"])  # plain JSON


# --- 007 US1: the Files tool's versions, notes and marks (research W2, W3, W9.6 to W9.10) -------

VERSION_KEYS = {"id", "n", "of", "v", "mtime", "size", "current", "present", "seen_at", "mark"}
NOTE_KEYS = {"id", "version_id", "rel", "kind", "x_pct", "y_pct", "t_ms", "page", "text", "state",
             "author", "author_removed", "mine", "created_at", "sent_at"}  # fmt: skip


def _wb_env(locs: paths.Locations, tmp_path: Path) -> tuple[Env, str, Path, dict[str, str]]:
    e, cid, member = _files_env(locs, tmp_path)
    h = {"x-rubban-csrf": e.login()}
    r = e.client.patch("/api/v1/projects/demo/settings",
                       json={"tools": {"files": True, "notes": True}}, headers=h)  # fmt: skip
    assert r.status_code == 200, r.text
    return e, cid, member, h


def _served(e: Env, cid: str) -> None:
    assert e.client.get(f"/api/v1/conversations/{cid}").status_code == 200


def _files(e: Env, cid: str) -> list[dict[str, object]]:
    r = e.client.get(f"/api/v1/conversations/{cid}/files")
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"files", "more", "at"}  # the service's time: "Checked ..."
    assert datetime.fromisoformat(r.json()["at"]).tzinfo is not None
    return r.json()["files"]


def _change(path: Path, data: bytes, mtime_ns: int) -> None:
    path.write_bytes(data)
    os.utime(path, ns=(mtime_ns, mtime_ns))


def _note(e: Env, cid: str, h: dict[str, str], vid: str, **kw: object):  # type: ignore[no-untyped-def]
    body = {"version_id": vid, "kind": "image", "x_pct": 18, "y_pct": 28,
            "text": "Logo too small here"} | kw  # fmt: skip
    return e.client.post(f"/api/v1/conversations/{cid}/notes", json=body, headers=h)


def test_files_lists_the_versions_seen_when_replies_were_served(
    locs: paths.Locations, tmp_path: Path
) -> None:
    """W9.7: a reply served records the version of each file it names; a later serving after
    the file changed adds the next one. Only the version the file matches now is present, and
    a missing file shows every version missing (Rubban keeps no copy)."""
    e, cid, member, _h = _wb_env(locs, tmp_path)
    promo = member / "out" / "promo.png"
    _change(promo, png(), 1_790_000_000_000_000_000)
    _reply(e, cid, "Made `out/promo.png`.")
    assert _files(e, cid) == []  # nothing seen yet
    _served(e, cid)
    [entry] = _files(e, cid)
    assert entry == {
        "rel": "out/promo.png", "name": "promo.png", "kind": "image", "size": len(png()),
        "present": True, "versions": entry["versions"],
    }  # fmt: skip
    [v1] = entry["versions"]
    assert set(v1) == VERSION_KEYS
    assert (v1["n"], v1["of"], v1["current"], v1["present"], v1["mark"]) == (1, 1, True, True, None)
    assert v1["v"] == f"1790000000000000000-{len(png())}"
    assert v1["mtime"] == "2026-09-21T14:13:20Z"
    _served(e, cid)
    assert len(_files(e, cid)[0]["versions"]) == 1  # the same version, seen again
    _change(promo, png() + b"later", 1_790_000_100_000_000_000)
    _served(e, cid)
    [entry] = _files(e, cid)
    newer, older = entry["versions"]
    assert (newer["n"], newer["of"], newer["current"], newer["present"]) == (2, 2, True, True)
    assert (older["n"], older["of"], older["current"], older["present"]) == (1, 2, False, False)
    assert older["id"] == v1["id"] and entry["size"] == len(png()) + 5
    promo.unlink()
    [entry] = _files(e, cid)
    assert entry["present"] is False and entry["kind"] is None
    assert [v["present"] for v in entry["versions"]] == [False, False]
    assert entry["size"] == len(png()) + 5  # the newest seen


def test_the_live_thread_records_versions_too(locs: paths.Locations, tmp_path: Path) -> None:
    e, cid, _member, _h = _wb_env(locs, tmp_path)
    _reply(e, cid, "see notes/summary.txt")
    assert e.client.get("/api/v1/threads/api").status_code == 200
    assert [f["rel"] for f in _files(e, cid)] == ["notes/summary.txt"]


def test_the_files_route_refuses_a_stale_version(locs: paths.Locations, tmp_path: Path) -> None:
    """W9.8: ``v=`` names the version the board shows; when the opened file is no longer it,
    409 ``stale_version`` and nothing is streamed."""
    e, cid, member, _h = _wb_env(locs, tmp_path)
    promo = member / "out" / "promo.png"
    _change(promo, png(), 1_790_000_000_000_000_000)
    _reply(e, cid, "`out/promo.png` and `notes/summary.txt`")
    _served(e, cid)
    by_rel = {f["rel"]: f for f in _files(e, cid)}
    v1 = by_rel["out/promo.png"]["versions"][0]["v"]
    ok = _get(e, cid, "out/promo.png", v=v1)
    assert ok.status_code == 200 and ok.content == png()
    _change(promo, png() + b"x", 1_790_000_100_000_000_000)
    stale = _get(e, cid, "out/promo.png", v=v1)
    assert (stale.status_code, stale.json()["error"]["code"]) == (409, "stale_version")
    _headers_ok(stale)
    assert png() not in stale.content
    text_v = by_rel["notes/summary.txt"]["versions"][0]["v"]
    assert _get(e, cid, "notes/summary.txt", v=text_v, preview="1").status_code == 200
    (member / "notes" / "summary.txt").write_text("rewritten, longer\n")
    r = _get(e, cid, "notes/summary.txt", v=text_v, preview="1")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "stale_version")
    for bad in ("1", "a-b", "-1-2", "1-2-3", "9" * 21 + "-1"):
        r = _get(e, cid, "out/promo.png", v=bad)
        assert (r.status_code, r.json()["error"]["code"]) == (400, "bad_request"), bad
    assert _get(e, cid, "out/promo.png").status_code == 200  # without v: the file as it is


def test_notes_crud_and_their_limits(locs: paths.Locations, tmp_path: Path) -> None:
    e, cid, _member, h = _wb_env(locs, tmp_path)
    _reply(e, cid, "Made `out/promo.png`.")
    _served(e, cid)
    vid = _files(e, cid)[0]["versions"][0]["id"]
    r = _note(e, cid, h, vid, text="سطر أول\n\tثم سطر", kind="video", t_ms=12_000)
    assert r.status_code == 201, r.text
    note = r.json()["note"]
    assert set(note) == NOTE_KEYS
    assert (note["text"], note["state"], note["mine"], note["t_ms"], note["page"]) == (
        "سطر أول\n\tثم سطر", "unsent", True, 12_000, None)  # fmt: skip
    for body, code in [
        ({"text": ""}, "empty_text"), ({"text": "  \n"}, "empty_text"),
        ({"text": "x" * 1001}, "note_too_long"), ({"text": "esc \x1b[201~"}, "control_characters"),
        ({"text": "cr\r"}, "control_characters"), ({"text": "c1 \x9b"}, "control_characters"),
        ({"text": 3}, "bad_request"), ({"x_pct": 100.5}, "bad_request"),
        ({"y_pct": -1}, "bad_request"), ({"x_pct": True}, "bad_request"),
        ({"x_pct": "5"}, "bad_request"), ({"t_ms": -1}, "bad_request"),
        ({"page": 0}, "bad_request"), ({"kind": "audio"}, "bad_request"),
        ({"version_id": 5}, "bad_request"),
        # Not a string or past SQLite's integers: refused, never a 500.
        ({"kind": ["image"]}, "bad_request"), ({"kind": {"image": 1}}, "bad_request"),
        ({"t_ms": 2**31}, "bad_request"), ({"page": 2**31}, "bad_request"),
        ({"t_ms": 2**63}, "bad_request"), ({"page": 2**70}, "bad_request"),
    ]:  # fmt: skip
        r = _note(e, cid, h, vid, **body)
        assert (r.status_code, r.json()["error"]["code"]) == (400, code), body
    assert _note(e, cid, h, vid, text="x" * 1000).status_code == 201
    other = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder="/x")
    foreign = repo.record_file_version(e.board.conn, other, "out/promo.png", 1, 1)
    assert _note(e, cid, h, foreign or "").status_code == 404  # another conversation's version
    assert _note(e, cid, h, "nope").status_code == 404
    for i in range(repo.MAX_UNSENT - 2):
        assert _note(e, cid, h, vid, text=f"n{i}").status_code == 201
    r = _note(e, cid, h, vid, text="one too many")
    assert (r.status_code, r.json()["error"]["code"]) == (409, "too_many_notes")
    assert r.json()["error"]["params"] == {"max": repo.MAX_UNSENT}
    query = {"rel": "out/promo.png", "version": vid}
    listed = e.client.get(f"/api/v1/conversations/{cid}/notes", params=query).json()["notes"]
    assert len(listed) == repo.MAX_UNSENT and listed[0]["id"] == note["id"]
    assert e.client.get(f"/api/v1/conversations/{cid}/notes",
                        params={"rel": "other.png"}).json()["notes"] == []  # fmt: skip
    r = e.client.patch(f"/api/v1/notes/{note['id']}", json={"text": "edited", "x_pct": 50},
                       headers=h)  # fmt: skip
    assert r.status_code == 200 and (r.json()["note"]["text"], r.json()["note"]["x_pct"]) == (
        "edited", 50.0)  # fmt: skip
    assert r.json()["note"]["y_pct"] == 28.0  # untouched
    for bad in ({}, {"text": "\x07"}, {"page": 0}, {"version_id": vid}, {"t_ms": 2**40},
                {"page": 2**31}):  # fmt: skip
        assert e.client.patch(f"/api/v1/notes/{note['id']}", json=bad, headers=h).status_code == 400
    assert e.client.delete(f"/api/v1/notes/{note['id']}", headers=h).status_code == 204
    assert e.client.delete(f"/api/v1/notes/{note['id']}", headers=h).status_code == 404
    sent = listed[1]["id"]
    taken = repo.reserve_file_notes(e.board.conn, cid, vid)
    repo.mark_file_notes_sent(e.board.conn, [n.id for n in taken])
    r = e.client.patch(f"/api/v1/notes/{sent}", json={"text": "late"}, headers=h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "note_sent")
    r = e.client.delete(f"/api/v1/notes/{sent}", headers=h)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "note_sent")
    assert e.client.post(f"/api/v1/conversations/{cid}/notes", json={"text": "no csrf"}
                         ).status_code == 403  # fmt: skip


def test_a_note_on_a_version_no_longer_present_is_refused(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e, cid, member, h = _wb_env(locs, tmp_path)
    promo = member / "out" / "promo.png"
    _reply(e, cid, "Made `out/promo.png`.")
    _served(e, cid)
    vid = _files(e, cid)[0]["versions"][0]["id"]
    _change(promo, png() + b"x", 1_790_000_100_000_000_000)
    r = _note(e, cid, h, vid)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "stale_version")
    promo.unlink()
    r = _note(e, cid, h, vid)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "stale_version")
    assert repo.file_notes(e.board.conn, cid) == []


def test_marks_are_recorded_and_never_sent(locs: paths.Locations, tmp_path: Path) -> None:
    e, cid, _member, h = _wb_env(locs, tmp_path)
    _reply(e, cid, "Made `out/promo.png`.")
    _served(e, cid)
    vid = _files(e, cid)[0]["versions"][0]["id"]
    url = f"/api/v1/conversations/{cid}/marks"
    r = e.client.put(url, json={"version_id": vid, "mark": "approved"}, headers=h)
    assert r.status_code == 200, r.text
    mark = r.json()["mark"]
    assert (mark["mark"], mark["mine"], mark["user"]) == ("approved", True, e.owner.display_name)
    assert _files(e, cid)[0]["versions"][0]["mark"]["mark"] == "approved"
    r = e.client.put(url, json={"version_id": vid, "mark": "changes"}, headers=h)
    assert r.json()["mark"]["mark"] == "changes"
    for bad in ({"version_id": vid, "mark": "maybe"}, {"version_id": vid}, {"mark": "approved"},
                {"version_id": vid, "mark": ["approved"]},
                {"version_id": vid, "mark": {}}):  # fmt: skip
        assert e.client.put(url, json=bad, headers=h).status_code == 400, bad
    assert e.client.put(url, json={"version_id": "nope", "mark": "approved"},
                        headers=h).status_code == 404  # fmt: skip
    r = e.client.put(url, json={"version_id": vid, "mark": None}, headers=h)
    assert r.status_code == 200 and r.json()["mark"] is None
    assert _files(e, cid)[0]["versions"][0]["mark"] is None
    msgs = e.client.get(f"/api/v1/conversations/{cid}").json()["record"]["messages"]
    assert [m["author"] for m in msgs] == ["agent"]  # nothing was sent or recorded


def test_clear_removes_versions_notes_and_marks(locs: paths.Locations, tmp_path: Path) -> None:
    e, cid, _member, h = _wb_env(locs, tmp_path)
    _reply(e, cid, "Made `out/promo.png`.")
    _served(e, cid)
    vid = _files(e, cid)[0]["versions"][0]["id"]
    assert _note(e, cid, h, vid).status_code == 201
    e.client.put(f"/api/v1/conversations/{cid}/marks", json={"version_id": vid, "mark": "approved"},
                 headers=h)  # fmt: skip
    assert e.client.delete(f"/api/v1/conversations/{cid}/record", headers=h).status_code == 200
    assert _files(e, cid) == []
    assert e.client.get(f"/api/v1/conversations/{cid}/notes").json()["notes"] == []
    for table in ("file_version", "file_note", "file_mark"):
        n = e.board.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        assert n == 0, table


# --- 011 contracts/api.md: tickets ---


def _ticket(e: Env, *, agents: tuple[str, ...] = ("api",)) -> tuple[str, str]:
    """A lead-started ticket with a stopped lead thread; ``agents`` join its roster."""
    conn = e.board.conn
    with repo.transaction(conn):
        t = repo.create_ticket(conn, workspace="demo", prefix="DE", started_agent="")
        lead = repo.create_conversation(conn, workspace="demo", member=None, folder="/w/lead",
                                        state="stopped", ticket_id=t.id)  # fmt: skip
        for a in agents:
            repo.add_to_roster(conn, t.id, a, added_by="user", added_how="mention",
                               source="board")  # fmt: skip
    return t.id, lead


def test_tickets_need_sign_in_and_list_with_their_roster(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e = make_env(locs, tmp_path)
    tid, lead = _ticket(e)
    for url in ("/api/v1/projects/demo/tickets", f"/api/v1/tickets/{tid}",
                "/api/v1/projects/demo/refs/1"):  # fmt: skip
        assert e.client.get(url).status_code == 401
    e.login()
    body = e.client.get("/api/v1/projects/demo/tickets").json()
    [item] = body["items"]
    assert (item["id"], item["ref"], item["state"]) == (tid, "DE-1", "open")
    roster = {r["agent"]: r for r in item["roster"]}
    assert roster[""]["state"] == "stopped" and roster[""]["conversation"] == lead
    assert roster["api"]["state_source"] == "roster" and roster["api"]["state_at"]  # V
    assert roster[""]["thread_id"] == "DE-1" and roster[""]["address"] == "DE-1"
    assert roster["api"]["state"] == "not_started" and roster["api"]["conversation"] is None
    assert roster["api"]["address"] == "DE-1-api"
    assert e.client.get("/api/v1/projects/demo/tickets", params={"state": "x"}).status_code == 400
    assert e.client.get("/api/v1/projects/nope/tickets").status_code == 404
    detail = e.client.get(f"/api/v1/tickets/{tid}").json()
    assert detail["lead_may_add"] is None and detail["lead_may_add_effective"] is False
    assert [t["thread_id"] for t in detail["threads"]] == ["DE-1"]


def test_013_close_with_an_outcome_links_both_and_a_user_prompt_ends_a_suggestion(
    locs: paths.Locations, tmp_path: Path
) -> None:
    from rubban.service.ingest import Ingest

    e = make_env(locs, tmp_path)
    a, _lead = _ticket(e)
    b, _other = _ticket(e)
    h = {"x-rubban-csrf": e.login()}
    close = f"/api/v1/tickets/{a}/close"
    r = e.client.post(close, json={"outcome": "finished"}, headers=h)
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_outcome"
    r = e.client.post(close, json={"outcome": "replaced", "replaced_by": a}, headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "replaced_by_invalid"
    assert repo.require_ticket(e.board.conn, a).state == "open"  # refused before anything
    # "suggested" counts only when it matches the Lead's current suggestion.
    repo.suggest_close(e.board.conn, a, "replaced", note=None, replaced_by=b)
    r = e.client.post(close, json={"outcome": "replaced", "replaced_by": "DE-2", "note": None,
                                   "suggested": True}, headers=h)  # fmt: skip
    assert r.status_code == 202, r.text
    outcome = r.json()["ticket"]["outcome"]
    assert outcome["value"] == "replaced" and outcome["suggested"] is True
    assert outcome["replaced_by"] == {"id": b, "ref": "DE-2", "title": ""}
    assert outcome["source"] == "board" and outcome["note"] is None
    other = e.client.get(f"/api/v1/tickets/{b}").json()
    assert other["replaces"] == [{"id": a, "ref": "DE-1", "title": ""}]
    put = e.client.put(f"/api/v1/tickets/{a}/outcome", json={"outcome": "done", "note": "ok"},
                       headers=h)  # fmt: skip
    assert put.status_code == 200 and put.json()["outcome"]["note"] == "ok"
    assert e.client.put(f"/api/v1/tickets/{b}/outcome", json={"outcome": "done"},
                        headers=h).status_code == 409  # still open  # fmt: skip
    listed = e.client.get("/api/v1/projects/demo/conversations", params={"outcome": "done"})
    assert [c["ticket_outcome"] for c in listed.json()["items"]] == ["done"]
    # The Lead suggests on b; the user writing to it again ends the suggestion.
    api = repo.create_conversation(e.board.conn, workspace="demo", member="api",
                                   folder=str(tmp_path / "ws" / "api"), ticket_id=b,
                                   thread_ref="api")  # fmt: skip
    repo.link_launch(e.board.conn, e.launch_id, api, "s1")
    repo.bind_claude_session(e.board.conn, e.launch_id, "s1", "2026-01-01T00:00:00.000+00:00")
    repo.suggest_close(e.board.conn, b, "done")
    assert e.client.get(f"/api/v1/tickets/{b}").json()["suggestion"]["outcome"] == "done"
    Ingest(e.board.conn).handle(json.dumps({
        "v": 1, "ws": "demo", "member": "api", "event": "UserPromptSubmit",
        "received_at": "2099-01-01T12:00:00.000+00:00", "session_id": "s1",
        "cwd": str(tmp_path / "ws" / "api"), "prompt_origin": "user",
    }))  # fmt: skip
    assert e.client.get(f"/api/v1/tickets/{b}").json()["suggestion"] is None
    kinds = [x["kind"] for x in repo.ticket_events(e.board.conn, b)]
    assert kinds[-2:] == ["close_suggested", "suggestion_dismissed"]


def test_a_typed_reference_resolves_to_its_ticket_and_thread(
    locs: paths.Locations, tmp_path: Path
) -> None:
    e = make_env(locs, tmp_path)
    tid, lead = _ticket(e)
    api = repo.create_conversation(e.board.conn, workspace="demo", member="api", folder="/w/api",
                                   state="stopped", ticket_id=tid, thread_ref="api")  # fmt: skip
    e.login()

    def ref(text: str) -> dict[str, object] | int:
        r = e.client.get(f"/api/v1/projects/demo/refs/{text}")
        return r.json() if r.status_code == 200 else r.status_code

    assert ref("1") == {"ticket": tid, "ref": "DE-1", "conversation": None, "agent": None}
    assert ref("de-1") == ref("DE-1") == ref("1")
    assert ref("DE-1-api") == {"ticket": tid, "ref": "DE-1", "conversation": api, "agent": "api"}
    assert ref("DE-1-web") == ref("DE-2") == ref("ZZ-1") == ref("x") == 404
    with repo.transaction(e.board.conn):
        repo.create_ticket(e.board.conn, workspace="other", prefix="OT", started_agent="")
    assert ref("OT-1") == 404  # another project's reference never opens here
    del lead


def test_rename_and_the_lead_may_add_switch(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    tid, lead = _ticket(e)
    url = f"/api/v1/tickets/{tid}"
    csrf = e.login("brother")
    assert e.client.patch(url, json={"title": "x"}).status_code == 403  # no CSRF header
    h = {"x-rubban-csrf": csrf}
    r = e.client.patch(url, json={"title": "  تخطيط الصفحة  "}, headers=h)
    assert r.status_code == 200 and r.json()["title"] == "تخطيط الصفحة"
    assert r.json()["title_source"] == "user" and r.json()["title_settled"] is True
    c = repo.get_conversation(e.board.conn, lead)
    assert c is not None and c.title == "تخطيط الصفحة"  # every thread at once (FR-034)
    # Who may start sessions is the owner's: a member of the board may not flip it.
    assert e.client.patch(url, json={"lead_may_add": True}, headers=h).status_code == 403
    assert e.client.patch(url, json={"title": "x" * 201}, headers=h).status_code == 400
    assert e.client.patch(url, json={"state": "closed"}, headers=h).status_code == 400
    h = {"x-rubban-csrf": e.login("owner")}
    r = e.client.patch(url, json={"lead_may_add": True}, headers=h)
    assert r.status_code == 200 and r.json()["lead_may_add_effective"] is True
    r = e.client.patch(url, json={"lead_may_add": None}, headers=h)
    assert r.json()["lead_may_add"] is None and r.json()["lead_may_add_effective"] is False


def test_removing_an_agent_keeps_its_record(locs: paths.Locations, tmp_path: Path) -> None:
    e = make_env(locs, tmp_path)
    tid, _lead = _ticket(e)
    h = {"x-rubban-csrf": e.login()}
    r = e.client.delete(f"/api/v1/tickets/{tid}/agents/api", headers=h)
    assert r.status_code == 200
    assert {x["agent"]: x["state"] for x in r.json()["roster"]}["api"] == "removed"
    assert e.client.delete(f"/api/v1/tickets/{tid}/agents/api", headers=h).status_code == 404
    assert e.client.post(f"/api/v1/tickets/{tid}/agents", json={"agent": "nobody"},
                         headers=h).status_code == 404  # fmt: skip
    assert e.client.post(f"/api/v1/tickets/{tid}/agents", json={"agent": "api", "choice": "x"},
                         headers=h).status_code == 400  # fmt: skip


def test_the_live_feed_shows_only_the_open_tickets_roster(
    locs: paths.Locations, tmp_path: Path
) -> None:
    """011 FR-011: with a ticket open, the threads are its roster's, each its own thread; a
    ticket of another project is never shown."""
    from typing import cast

    from fastapi import WebSocket

    from rubban.service import live

    e = make_env(locs, tmp_path)
    tid, lead = _ticket(e, agents=())
    viewer = cast(WebSocket, object())
    e.board.ticket_views[viewer] = tid
    ws = live.project_config(e.board, "demo")
    assert ws is not None
    t = live.viewed_ticket(e.board, viewer, ws)
    assert t is not None and live.ticket_threads(e.board, t) == {"room": lead}
    other = ws.model_copy(update={"name": "other"})
    assert live.viewed_ticket(e.board, viewer, other) is None


def test_a_leads_request_waits_in_needs_you_until_decided(
    locs: paths.Locations, tmp_path: Path
) -> None:
    """011 FR-014, FR-018: a lead's request for a member is a Needs you item of its own, naming
    its conversation; the user declines (or approves) it once."""
    e = make_env(locs, tmp_path)
    tid, _lead = _ticket(e, agents=())
    req = repo.create_agent_request(e.board.conn, tid, "api", e.launch_id)
    h = {"x-rubban-csrf": e.login()}
    [summary] = e.client.get("/api/v1/projects").json()["projects"]
    items = [i for i in summary["needs_you_items"] if i.get("kind") == "agent_request"]
    assert summary["needs_you"] >= 1 and len(items) == 1
    assert (items[0]["request"], items[0]["ref"], items[0]["agent"]) == (req.id, "DE-1", "api")
    assert items[0]["code"] is None  # nothing holds api: a plain approve
    url = f"/api/v1/agent-requests/{req.id}"
    assert e.client.post(url, json={"decision": "maybe"}, headers=h).status_code == 400
    assert (
        e.client.post(url, json={"decision": "approve", "choice": "x"}, headers=h).status_code
        == 400
    )
    assert e.client.post("/api/v1/agent-requests/nope", json={"decision": "decline"},
                         headers=h).status_code == 404  # fmt: skip
    assert e.client.post(url, json={"decision": "decline"}, headers=h).status_code == 202
    again = e.client.post(url, json={"decision": "decline"}, headers=h)
    assert again.status_code == 409 and again.json()["error"]["code"] == "request_not_pending"
    [summary] = e.client.get("/api/v1/projects").json()["projects"]
    assert not [i for i in summary["needs_you_items"] if i.get("kind") == "agent_request"]


def test_approving_a_switch_needs_the_right_to_stop_too(
    locs: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """011 FR-020: switch stops the other conversations' threads, so approving a lead's request
    with it is checked as a stop as well, as adding with switch is."""
    from rubban.service import app as app_mod
    from rubban.service.authz import Action

    e = make_env(locs, tmp_path)
    tid, _lead = _ticket(e, agents=())
    req = repo.create_agent_request(e.board.conn, tid, "api", e.launch_id)
    h = {"x-rubban-csrf": e.login()}
    allowed = app_mod.authorize
    monkeypatch.setattr(app_mod, "authorize",
                        lambda user, action, target=None: action is not Action.CONVERSATION_STOP
                        and allowed(user, action, target))  # fmt: skip
    url = f"/api/v1/agent-requests/{req.id}"
    r = e.client.post(url, json={"decision": "approve", "choice": "switch"}, headers=h)
    assert r.status_code == 403
    assert repo.get_agent_request(e.board.conn, req.id).state == "pending"  # nothing decided
    assert e.client.post(url, json={"decision": "decline"}, headers=h).status_code == 202


def test_a_copy_alone_never_makes_an_agent_busy_elsewhere(
    locs: paths.Locations, tmp_path: Path
) -> None:
    """011 FR-016 with FR-073: the state says busy elsewhere only for threads busy_in names."""
    from rubban.service import live

    e = make_env(locs, tmp_path)
    conn = e.board.conn
    here, _ = _ticket(e)
    other, _ = _ticket(e, agents=())
    with repo.transaction(conn):
        copy = repo.create_conversation(conn, workspace="demo", member="api", folder="/w/api",
                                        worktree="fix", ticket_id=other,
                                        thread_ref="api")  # fmt: skip
    ws = live.project_config(e.board, "demo")
    assert ws is not None
    t = repo.require_ticket(conn, here)
    lid = repo.record_launch(
        conn, workspace="demo", member="api", kind="member_session", tmux_session="s",
        tmux_window="w", argv=["claude"], settings_path="/x", cwd="/w/api",
        hook_token_hash="h", session_name="DE-2-api",
    )  # fmt: skip
    repo.link_launch(conn, lid, copy, "sess-copy")
    repo.claim_folder(conn, folder="/w/api/.claude/worktrees/fix", conversation_id=copy,
                      launch_id=lid, limit=3)  # fmt: skip
    assert repo.running_threads(conn, "demo", "api")  # the copy runs ...
    assert live.busy_in(e.board, t, "api", ws) == []
    assert live.agent_state(e.board, t, "api", None) == "not_started"  # ... and is not "busy"
    conn.execute("UPDATE conversation SET worktree = NULL WHERE id = ?", (copy,))
    assert live.agent_state(e.board, t, "api", None) == "busy_elsewhere"


def test_the_shared_folder_warning_says_who_may_change_files(
    locs: paths.Locations, tmp_path: Path
) -> None:
    """011 FR-023, FR-024 (research R8): from what Rubban observed only."""
    from rubban.service import live

    e = make_env(locs, tmp_path)
    conn = e.board.conn
    ws = live.project_config(e.board, "demo")
    assert ws is not None

    def thread(n: int, mode: str = "normal", *, bootstrap: bool = False) -> tuple[str, str]:
        with repo.transaction(conn):
            t = repo.create_ticket(conn, workspace="demo", prefix="DE", started_agent="api",
                                   bootstrap=bootstrap)  # fmt: skip
            cid = repo.create_conversation(conn, workspace="demo", member="api", folder="/w/api",
                                           start_mode=mode, ticket_id=t.id)  # fmt: skip
            lid = repo.record_launch(conn, workspace="demo", member="api", kind="member_session",
                                     tmux_session="rub_demo_api", tmux_window=f"DE-{n}", argv=[],
                                     settings_path=None, session_name=f"DE-{n}")  # fmt: skip
            repo.link_launch(conn, lid, cid, f"s{n}")
            repo.claim_folder(conn, folder="/w/api", conversation_id=cid, launch_id=lid, limit=4)
        repo.add_observation(conn, launch_id=lid, source="hook:SessionStart",
                             kind="session_started")  # fmt: skip
        return cid, lid

    one, l1 = thread(1)
    assert live.shared_folder(e.board, one, ws) is None  # alone in its folder: nothing to say
    planner, _ = thread(2, mode="plan")
    warn = live.shared_folder(e.board, one, ws)
    assert warn is not None and warn["level"] == "info"  # the other one cannot change files
    assert [(o["ref"], o["write_state"]) for o in warn["others"]] == [("DE-2", "read_only")]
    writer, l3 = thread(3)
    repo.add_observation(conn, launch_id=l3, source="hook:UserPromptSubmit",
                         kind="prompt_submitted", prompt_id="p")  # fmt: skip
    repo.add_observation(conn, launch_id=l3, source="hook:PreToolUse", kind="tool_started",
                         prompt_id="p", detail={"tool_name": "Edit"})  # fmt: skip
    warn = live.shared_folder(e.board, one, ws)
    assert warn is not None and warn["level"] == "caution"  # two may change files: be careful
    states = {o["ref"]: o["write_state"] for o in warn["others"]}
    assert states == {"DE-2": "read_only", "DE-3": "changing_now"}
    seen_by_writer = live.shared_folder(e.board, writer, ws)
    assert seen_by_writer is not None
    assert {o["ref"]: o["write_state"] for o in seen_by_writer["others"]}["DE-1"] in (
        "may_change", "unknown")  # fmt: skip
    thread(4, bootstrap=True)  # rub up's lead thread nobody used: hidden, never asked
    warn = live.shared_folder(e.board, one, ws)
    assert warn is not None and {o["ref"] for o in warn["others"]} == {"DE-2", "DE-3"}
    del planner, l1


def test_items_and_me_carry_what_the_board_keys_by(locs: paths.Locations, tmp_path: Path) -> None:
    """011: a conversation item names its ticket and thread; /me names the user."""
    e = make_env(locs, tmp_path)
    tid, lead = _ticket(e, agents=())
    e.login()
    item = e.client.get(f"/api/v1/conversations/{lead}").json()["conversation"]
    assert (item["ticket"], item["ref"], item["thread_ref"]) == (tid, "DE-1", "")
    assert e.client.get("/api/v1/me").json()["id"] == e.owner.id


def test_lead_conversations_sharing_the_leads_folder_are_not_warned_about(
    locs: paths.Locations, tmp_path: Path
) -> None:
    """The lead's folder is Rubban's own; several lead conversations there change no project."""
    from rubban.service import live

    e = make_env(locs, tmp_path)
    conn = e.board.conn
    ws = live.project_config(e.board, "demo")
    assert ws is not None
    folder = str(locs.lead_dir("demo"))
    cids = []
    for n in (1, 2):
        cid = repo.create_conversation(conn, workspace="demo", member=None, folder=folder)
        lid = repo.record_launch(conn, workspace="demo", member=None, kind="lead_session",
                                 tmux_session="rub_demo_lead", tmux_window=f"DE-{n}", argv=[],
                                 settings_path=None)  # fmt: skip
        repo.link_launch(conn, lid, cid, f"l{n}")
        with repo.transaction(conn):
            repo.claim_folder(conn, folder=folder, conversation_id=cid, launch_id=lid, limit=3)
        cids.append(cid)
    assert live.shared_folder(e.board, cids[0], ws) is None
