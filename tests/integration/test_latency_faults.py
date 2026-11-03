"""Latency and fault injection against a real service, a private tmux and the fake claude (T088).

SC-005: p95 hook-to-board latency under 2 s over 200 scripted events.
SC-007: a hook adds at most 1 s to a turn with the service stopped or hung.
SC-002: `rub up` of 5 members (plus the lead) in under 60 s.
SC-008: hooks disabled, pane killed, service restarted mid-turn, every pane killed ("sleep"):
        no card ever shows a definite state that contradicts reality.
"""

from __future__ import annotations

import json
import os
import shlex
import socket
import statistics
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest
from websockets.sync.client import connect

from rubban import hookfwd, paths
from rubban.launch import tmux
from rubban.service import auth
from rubban.service import runner as svc
from rubban.store import db
from tests.integration.test_up_down import invoke, wait

PASSWORD = "latency-test-password"  # test-only, for a throwaway service


@pytest.fixture
def env(
    locs: paths.Locations, fake_claude_bin: Path, tmux_socket: str
) -> Iterator[paths.Locations]:
    """Isolated locations, the fake claude and a private tmux; the service is stopped after."""
    yield locs
    svc.stop(locs)
    wait(lambda: svc.running_pid(locs) is None, 5)


def write_ws(tmp_path: Path, members: list[str], lead: bool = False) -> tuple[Path, Path]:
    root = tmp_path / "root"
    text = f'schema = 1\nname = "demo"\nroot = "{root}"\n\n[lead]\nenabled = {str(lead).lower()}\n'
    for m in members:
        (root / m / ".git").mkdir(parents=True)
        text += f'\n[[members]]\nname = "{m}"\npath = "{root / m}"\n'
    f = tmp_path / "demo.toml"
    f.write_text(text)
    return root, f


def lanes() -> dict[str, tuple[str, str | None]]:
    code, out = invoke("status", "--json")
    assert code == 0, out
    return {s["name"]: (s["lane"], s["reason"]) for s in json.loads(out)["sessions"]}


def hook_args(locs: paths.Locations, member: str, ws: str = "demo") -> list[str]:
    """The forwarder arguments of the member's running launch, from the settings file Rubban
    wrote for it (secret and launch id included)."""
    from rubban.store import db, repo

    conn = db.connect(locs.database)
    launch = next(
        lch for lch in reversed(repo.active_launches(conn, ws))
        if lch.name == member and lch.kind != "aux_window"
    )  # fmt: skip
    conn.close()
    command = json.loads(Path(str(launch.settings_path)).read_text())["hooks"]["Stop"][0]["hooks"]
    argv = shlex.split(command[0]["command"])
    return argv[argv.index("rubban.hookfwd") + 1 :]


def hook(locs: paths.Locations, member: str, payload: dict[str, object], ws: str = "demo") -> None:
    """One event through the real forwarder code, as this session's own hook would send it."""
    hookfwd.run(hook_args(locs, member, ws), json.dumps(payload).encode())


def adopt(locs: paths.Locations, root: Path, member: str, session: str) -> None:
    """Start a conversation we control in the member's launch (binds like a fresh /clear)."""
    hook(locs, member, {"hook_event_name": "SessionStart", "session_id": session,
                        "session_title": member, "cwd": str(root / member)})  # fmt: skip


def pane_pid(member: str) -> int:
    window = tmux.windows(f"rub_demo_{member}")[0].name  # 011: the thread's own window
    r = subprocess.run(
        [*tmux._base(), "list-panes", "-t", f"=rub_demo_{member}:={window}", "-F", "#{pane_pid}"],  # pyright: ignore[reportPrivateUsage]
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return int(r.stdout.split()[0])


def up(env: paths.Locations, tmp_path: Path, members: list[str], lead: bool = False) -> Path:
    root, f = write_ws(tmp_path, members, lead)
    assert invoke("init", "--from", str(f))[0] == 0
    code, out = invoke("up", "-w", "demo", "--all-members")
    assert code == 0, out
    assert wait(lambda: svc.running_pid(env) is not None)
    return root


def board_socket(env: paths.Locations):  # type: ignore[no-untyped-def]
    conn = db.connect(env.database)
    auth.create_user(conn, "owner", PASSWORD)
    conn.close()
    port = tomllib.loads(env.service_config.read_text())["listen"]["port"]
    base = f"http://127.0.0.1:{port}"
    r = httpx.post(f"{base}/api/v1/auth/login", json={"username": "owner", "password": PASSWORD})
    assert r.status_code == 200, r.text
    cookie = f"rubban_session={r.cookies['rubban_session']}"
    return connect(
        f"ws://127.0.0.1:{port}/api/v1/live",
        additional_headers={"Cookie": cookie, "Origin": base},
        open_timeout=5,
    )


def lane_of(cards: list[dict[str, object]], member: str) -> object:
    return next((c["lane"] for c in cards if c["name"] == member), None)


@pytest.mark.timeout(240)
def test_sc005_p95_hook_to_board_under_two_seconds(env: paths.Locations, tmp_path: Path) -> None:
    root = up(env, tmp_path, ["api"])
    adopt(env, root, "api", "lat")
    hook(env, "api", {"hook_event_name": "UserPromptSubmit", "session_id": "lat",
                      "session_title": "api", "prompt_id": "p1", "prompt": "go"})  # fmt: skip
    samples: list[float] = []
    with board_socket(env) as ws:
        for i in range(200):
            event, expected = (
                ("PermissionRequest", "waiting_on_me") if i % 2 == 0 else ("PreToolUse", "working")
            )
            t0 = time.monotonic()
            hook(env, "api", {"hook_event_name": event, "session_id": "lat", "prompt_id": "p1",
                              "tool_name": "Bash"})  # fmt: skip
            while True:
                msg = json.loads(ws.recv(timeout=10))
                if msg["type"] == "cards" and lane_of(msg["cards"], "api") == expected:
                    break
            samples.append(time.monotonic() - t0)
    p95 = statistics.quantiles(samples, n=20)[-1]
    print(f"SC-005: n={len(samples)} median={statistics.median(samples):.3f}s p95={p95:.3f}s")
    assert p95 < 2.0


def test_sc005_needs_you_reaches_home_from_another_project(
    env: paths.Locations, tmp_path: Path
) -> None:
    """002 US3 / FR-023: a wait in a project nobody is viewing reaches the live summary within
    the same p95 < 2 s (T056)."""
    up(env, tmp_path, ["api"])  # "demo": the board's default view
    other = tmp_path / "other-root"
    (other / "svc" / ".git").mkdir(parents=True)
    f = tmp_path / "other.toml"
    f.write_text(f'schema = 1\nname = "other"\nroot = "{other}"\n\n[lead]\nenabled = false\n\n'
                 f'[[members]]\nname = "svc"\npath = "{other / "svc"}"\n')  # fmt: skip
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("up", "--all-members", "-w", "other")[0] == 0

    def other_hook(payload: dict[str, object]) -> None:
        hook(env, "svc", payload, ws="other")

    session = repo_session(env, "other", "svc")
    other_hook({"hook_event_name": "UserPromptSubmit", "session_id": session,
                "session_title": "svc", "prompt_id": "p1", "prompt": "go"})  # fmt: skip
    samples: list[float] = []
    with board_socket(env) as ws:
        for i in range(40):
            event, wanted = ("PermissionRequest", 1) if i % 2 == 0 else ("PreToolUse", 0)
            t0 = time.monotonic()
            other_hook({"hook_event_name": event, "session_id": session, "prompt_id": "p1",
                        "tool_name": "Bash"})  # fmt: skip
            while True:
                msg = json.loads(ws.recv(timeout=10))
                if msg["type"] != "summary":
                    continue
                o = next(p for p in msg["projects"] if p["project"] == "other")
                if o["needs_you"] == wanted:
                    break
            samples.append(time.monotonic() - t0)
    p95 = statistics.quantiles(samples, n=20)[-1]
    print(f"SC-005 cross-project: n={len(samples)} p95={p95:.3f}s")
    assert p95 < 2.0
    invoke("down", "-w", "other")


def repo_session(locs: paths.Locations, ws: str, member: str) -> str:
    """The Claude session id Rubban chose for the member's running conversation."""
    from rubban.store import db, repo

    conn = db.connect(locs.database)
    launch = next(lch for lch in repo.active_launches(conn, ws) if lch.name == member)
    current = repo.current_session(conn, launch.id)
    conn.close()
    assert current is not None and current[1]
    return current[1]


def _timed_hook(sock: Path, spool: Path, payload: dict[str, object], member: str) -> float:
    t0 = time.monotonic()
    r = subprocess.run(
        [sys.executable, "-m", "rubban.hookfwd", "--ws", "demo", "--member", member,
         "--socket", str(sock), "--spool", str(spool)],
        input=json.dumps(payload).encode(), capture_output=True, timeout=10,
    )  # fmt: skip
    assert r.returncode == 0 and r.stdout == b""
    return time.monotonic() - t0


def test_sc007_hook_cost_with_service_stopped_or_hung(locs: paths.Locations) -> None:
    spool = locs.spool / "demo.jsonl"
    big = {"hook_event_name": "Stop", "session_id": "s", "last_assistant_message": "ج" * 16_000}
    stopped = _timed_hook(locs.runtime / "absent.sock", spool, big, "lead")
    # Hung: the service accepts but never reads, and the line is larger than the socket buffer.
    hung_path = locs.runtime / "hung.sock"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(hung_path))
    srv.listen(1)
    try:
        hung = _timed_hook(hung_path, spool, big, "lead")
        lines = spool.read_text().splitlines()
        if len(lines) == 1:
            # Linux: a unix socket buffers far more than the largest line rub-hook sends, so the
            # event waits in the hung service's socket instead (macOS buffers ~8 KB: spooled).
            conn, _ = srv.accept()
            conn.settimeout(2)
            got = b""
            while not got.endswith(b"\n"):
                chunk = conn.recv(65536)
                if not chunk:
                    break
                got += chunk
            conn.close()
            lines.append(got.decode())
    finally:
        srv.close()
    print(f"SC-007: stopped={stopped:.3f}s hung={hung:.3f}s")
    assert stopped < 1.0 and hung < 1.0
    assert len(lines) == 2  # nothing lost: both events wait for the service (spool or socket)


def test_sc007_hooks_never_block_the_turn(env: paths.Locations, tmp_path: Path) -> None:
    up(env, tmp_path, ["api"])
    files = list((env.state / "workspaces/demo/launch").glob("*.settings.json"))
    assert len(files) == 1  # one launch, one settings file (per launch since 002)
    settings = json.loads(files[0].read_text())
    entries = [h for groups in settings["hooks"].values() for g in groups for h in g["hooks"]]
    assert entries and all(h["async"] is True for h in entries)  # Claude Code never waits


@pytest.mark.timeout(120)
def test_sc002_up_of_five_members_under_sixty_seconds(env: paths.Locations, tmp_path: Path) -> None:
    t0 = time.monotonic()
    up(env, tmp_path, ["m1", "m2", "m3", "m4", "m5"], lead=True)
    sessions = {s.name for s in tmux.owned_sessions("demo")}
    elapsed = time.monotonic() - t0
    print(f"SC-002: {len(sessions)} sessions in {elapsed:.1f}s")
    assert sessions == {f"rub_demo_m{i}" for i in range(1, 6)} | {"rub_demo_lead"}
    assert elapsed < 60


DEFINITE = {"working", "waiting_on_me", "ready_to_review", "idle"}


def never(pred: Callable[[], bool], seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if pred():
            return False
        time.sleep(0.2)
    return True


@pytest.mark.timeout(120)
def test_sc008_hooks_disabled_is_never_shown_as_a_definite_state(
    env: paths.Locations, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", "")  # the sessions run, but no hook ever fires
    up(env, tmp_path, ["api", "web"])
    assert never(lambda: any(lane in DEFINITE for lane, _ in lanes().values()), 4)
    assert all(lane == "unknown" for lane, _ in lanes().values())


@pytest.mark.timeout(180)
def test_sc008_pane_killed_restart_mid_turn_and_sleep(env: paths.Locations, tmp_path: Path) -> None:
    root = up(env, tmp_path, ["api", "web"])
    assert wait(lambda: lanes() == {"api": ("idle", None), "web": ("idle", None)} or
                all(v[0] == "idle" for v in lanes().values()), 10), lanes()  # fmt: skip

    # 1. A killed pane is Offline, never left in its last lane.
    os.kill(pane_pid("api"), 9)
    assert wait(lambda: lanes()["api"][0] == "offline", 15), lanes()

    # 2. Service restarted mid-turn: the Stop sent while it was down is replayed from the spool,
    #    with its original time, and the card moves on only then.
    adopt(env, root, "web", "mid")
    hook(env, "web", {"hook_event_name": "UserPromptSubmit", "session_id": "mid",
                      "session_title": "web", "prompt_id": "t1", "prompt": "go"})  # fmt: skip
    assert wait(lambda: lanes()["web"][0] == "working", 10), lanes()
    assert svc.stop(env)
    sent_at = time.time()
    hook(env, "web", {"hook_event_name": "Stop", "session_id": "mid", "prompt_id": "t1"})
    assert (env.spool / "demo.jsonl").read_text().strip()  # waiting in the spool
    assert lanes()["web"][0] == "working"  # last known state while nobody could hear the Stop
    time.sleep(1.5)
    svc.start_detached(env, "demo")
    assert wait(lambda: lanes()["web"][0] == "ready_to_review", 15), lanes()
    _code, out = invoke("status", "--json")
    web = next(s for s in json.loads(out)["sessions"] if s["name"] == "web")
    assert web["age_seconds"] >= int(time.time() - sent_at) - 1  # the original time, not replay

    # 3. "Sleep": every pane dies at once. Every card goes Offline; none claims to be working.
    os.kill(pane_pid("web"), 9)
    assert wait(lambda: all(lane == "offline" for lane, _ in lanes().values()), 15), lanes()
    assert never(lambda: any(lane in DEFINITE for lane, _ in lanes().values()), 3)
