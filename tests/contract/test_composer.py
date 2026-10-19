"""contracts/service-api.md compose + research E16 guards (FR-052, FR-065, FR-073)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rubban import paths
from rubban.config import models as cfg
from rubban.service import composer as comp
from rubban.service.app import create_app
from rubban.store import repo
from tests.contract.conftest import Env, make_env

ARABIC = "رتّب ملفات الإعداد\nثم أخبرني بما تغيّر 4"
PROMPT = "\u276f \n"  # Claude Code's input-box marker


class FakeTmux:
    """Records what would reach the session, in order."""

    def __init__(self, screen: str = PROMPT) -> None:
        self.events: list[tuple[str, str]] = []
        self.screen = screen

    def paste(self, session: str, text: str, window: str = "claude") -> None:
        self.events.append(("paste", text))

    def press_enter(self, session: str, window: str = "claude") -> None:
        self.events.append(("enter", session))

    def capture(self, session: str, window: str = "claude", history: int = 200) -> str | None:
        return self.screen


def env_with(
    locs: paths.Locations,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    enabled: bool = True,
    screen: str = PROMPT,
) -> tuple[Env, FakeTmux, str]:
    e = make_env(locs, tmp_path, cfg.Service.model_validate({"composer": {"enabled": enabled}}))
    e.client = TestClient(create_app(e.board), base_url="http://testserver")
    fake = FakeTmux(screen)
    for name in ("paste", "press_enter", "capture"):
        monkeypatch.setattr(comp.tmux, name, getattr(fake, name))
    monkeypatch.setattr(comp, "SETTLE_SECONDS", 0)
    csrf = e.login()
    return e, fake, csrf


def make_idle(e: Env) -> None:
    repo.add_observation(
        e.board.conn, launch_id=e.launch_id, source="hook:x", kind="session_started"
    )


def compose(e: Env, csrf: str, text: str = ARABIC):
    return e.client.post(f"/api/v1/cards/{e.launch_id}/compose", json={"text": text},
                         headers={"x-rubban-csrf": csrf})  # fmt: skip


def outcomes(e: Env) -> list[tuple[str, str]]:
    rows = e.board.conn.execute("SELECT user_id, outcome FROM composer_entry ORDER BY sent_at")
    return [(r["user_id"], r["outcome"]) for r in rows]


def test_delivers_exact_text_as_one_paste_then_one_enter(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    r = compose(e, csrf)
    assert r.status_code == 202, r.text
    assert fake.events == [("paste", ARABIC), ("enter", "rub_demo_api")]  # byte-for-byte, once
    assert outcomes(e) == [(e.owner.id, "delivered")]


@pytest.mark.parametrize(
    ("kind", "code"),
    [
        ("permission_requested", "waiting_on_me"),
        ("pane_dead", "offline"),
        ("tool_started", "working"),
    ],
)
def test_refuses_unless_idle_and_sends_nothing(
    locs, tmp_path, monkeypatch, kind: str, code: str
) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    if kind != "pane_dead":
        repo.add_observation(
            e.board.conn, launch_id=e.launch_id, source="hook:x", kind="prompt_submitted"
        )
    repo.add_observation(
        e.board.conn,
        launch_id=e.launch_id,
        source="tmux" if kind == "pane_dead" else "hook:x",
        kind=kind,
    )
    r = compose(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == code
    assert fake.events == []


def test_dialog_on_screen_means_no_enter(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    dialog = " Do you want to proceed?\n \u276f 1. Yes\n Esc to cancel\n"
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, screen=dialog)
    make_idle(e)
    r = compose(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_submitted_dialog"
    assert ("enter", "rub_demo_api") not in fake.events  # E16: Enter would approve the dialog
    assert outcomes(e)[-1][1] == "failed"


def test_disabled_by_default(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch, enabled=False)
    make_idle(e)
    r = compose(e, csrf)
    assert r.status_code == 409 and r.json()["error"]["code"] == "composer_disabled"
    assert fake.events == []
    card = e.client.get("/api/v1/cards").json()["cards"][0]
    assert (
        card["composer_available"] is False and card["composer_block_reason"] == "composer_disabled"
    )
    assert cfg.Service().composer.enabled is False


def test_concurrent_composes_never_interleave(locs, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    e, fake, _csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    c = comp.Composer(e.board.conn, enabled=True)
    launch = repo.get_launch(e.board.conn, e.launch_id)
    assert launch is not None

    async def go() -> None:
        await asyncio.gather(*(c.deliver(e.owner.id, launch, f"text-{i}") for i in range(5)))

    asyncio.run(go())
    kinds = [k for k, _ in fake.events]
    assert kinds == ["paste", "enter"] * 5  # each paste is followed by its own Enter


@pytest.mark.parametrize("bad", [{"text": ""}, {"text": "   "}, {"text": "x" * 8001}, {}])
def test_rejects_empty_or_oversized_text(locs, tmp_path, monkeypatch, bad: dict[str, str]) -> None:  # type: ignore[no-untyped-def]
    e, fake, csrf = env_with(locs, tmp_path, monkeypatch)
    make_idle(e)
    r = e.client.post(
        f"/api/v1/cards/{e.launch_id}/compose", json=bad, headers={"x-rubban-csrf": csrf}
    )
    assert r.status_code == 400
    assert fake.events == []
