from __future__ import annotations

import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from rubban.launch import tmux


def _wait(pred: Callable[[], bool], timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def test_create_tags_and_lists_owned(tmux_socket: str, tmp_path: Path) -> None:
    tmux.create_session(
        name="rub_demo_api", workspace="demo", member="api", cwd=tmp_path,
        window="claude", argv=["sleep", "30"],
    )  # fmt: skip
    owned = tmux.owned_sessions("demo")
    assert [(s.name, s.member) for s in owned] == [("rub_demo_api", "api")]


def test_untagged_clash_is_refused_and_untouched(tmux_socket: str, tmp_path: Path) -> None:
    subprocess.run(
        ["tmux", "-L", tmux_socket, "new-session", "-d", "-s", "rub_demo_api", "sleep 30"],
        check=True,
    )
    with pytest.raises(tmux.TmuxError) as exc:
        tmux.create_session(
            name="rub_demo_api", workspace="demo", member="api", cwd=tmp_path,
            window="claude", argv=["sleep", "30"],
        )  # fmt: skip
    assert exc.value.code == "name_clash"
    assert tmux.kill_owned("demo") == []
    assert tmux.find("rub_demo_api") is not None  # the user's session survives


def test_kill_owned_spares_other_sessions(tmux_socket: str, tmp_path: Path) -> None:
    subprocess.run(
        ["tmux", "-L", tmux_socket, "new-session", "-d", "-s", "users-own", "sleep 30"],
        check=True,
    )
    tmux.create_session(
        name="rub_demo_api", workspace="demo", member="api", cwd=tmp_path,
        window="claude", argv=["sleep", "30"],
    )  # fmt: skip
    assert tmux.kill_owned("demo") == ["rub_demo_api"]
    assert tmux.find("users-own") is not None
    assert tmux.find("rub_demo_api") is None


def test_aux_window_exit_is_observed(tmux_socket: str, tmp_path: Path) -> None:
    tmux.create_session(
        name="rub_demo_api", workspace="demo", member="api", cwd=tmp_path,
        window="claude", argv=["sleep", "30"],
    )  # fmt: skip
    tmux.add_window(session="rub_demo_api", window="dev", cwd=tmp_path, command="exit 3")
    assert _wait(lambda: any(w.name == "dev" and w.dead for w in tmux.windows("rub_demo_api")))
    dev = next(w for w in tmux.windows("rub_demo_api") if w.name == "dev")
    assert dev.exit_status == 3


def test_paste_delivers_exact_multiline_unicode(tmux_socket: str, tmp_path: Path) -> None:
    out = tmp_path / "got.txt"
    tmux.create_session(
        name="rub_demo_api", workspace="demo", member="api", cwd=tmp_path,
        window="claude", argv=["sh", "-c", f"cat > {out}"],
    )  # fmt: skip
    text = "مرحبا\nسطر ثاني 4"
    tmux.paste("rub_demo_api", text)
    tmux.press_enter("rub_demo_api")
    expected = text + "\n"  # the single Enter ends the line; nothing else is added
    assert _wait(lambda: out.exists() and out.read_text("utf-8") == expected)
    assert out.read_text("utf-8") == expected


def test_claude_windows_pass_terminal_signals_through(tmux_socket: str, tmp_path: Path) -> None:
    # Claude Code's tmux advice (docs: terminal-config, "Configure tmux"): passthrough lets its
    # notifications and progress bar reach the terminal of whoever attaches. Set on Rubban's own
    # Claude windows only, never server-wide, so the user's other tmux sessions are unchanged.
    tmux.create_session(
        name="rub_demo_api", workspace="demo", member="api", cwd=tmp_path,
        window="claude", argv=["sleep", "30"],
    )  # fmt: skip
    tmux.add_window_argv(session="rub_demo_api", window="c2", cwd=tmp_path, argv=["sleep", "30"])
    tmux.add_window(session="rub_demo_api", window="dev", cwd=tmp_path, command="sleep 30")

    def opt(target: str, *scope: str) -> str:
        out = subprocess.run(
            ["tmux", "-L", tmux_socket, "show-options", *scope, "-v", "-t", target,
             "allow-passthrough"],
            capture_output=True, text=True, check=True,
        )  # fmt: skip
        return out.stdout.strip()

    assert opt("=rub_demo_api:=claude", "-w") == "on"
    assert opt("=rub_demo_api:=c2", "-w") == "on"
    assert opt("=rub_demo_api:=dev", "-w") == ""  # a side window: not Claude, left as tmux has it
    assert opt("=rub_demo_api:=claude", "-gw") == "off"  # never changed globally


def test_sessions_never_inherit_a_remote_control_id(
    tmux_socket: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Measured (002 research F-rc): a hook saw the launching shell's own Remote Control id,
    inherited through the environment. Rubban's Claude windows start without it, whatever the
    tmux server or the launching process carries."""
    monkeypatch.setenv("CLAUDE_CODE_BRIDGE_SESSION_ID", "session_01LaunchingShellsOwn")
    tmux.create_session(
        name="rub_demo_api", workspace="demo", member="api", cwd=tmp_path,
        window="claude", argv=["sleep", "30"],
    )  # fmt: skip
    subprocess.run(
        ["tmux", "-L", tmux_socket, "set-environment", "-g", "CLAUDE_CODE_BRIDGE_SESSION_ID",
         "session_01TmuxServersOwnId"],
        check=True,
    )  # fmt: skip
    seen = {name: tmp_path / f"{name}.txt" for name in ("first", "c2")}
    probe = 'printf %s "${CLAUDE_CODE_BRIDGE_SESSION_ID-unset}" > "$0"; sleep 30'
    tmux.create_session(
        name="rub_demo_web", workspace="demo", member="web", cwd=tmp_path,
        window="claude", argv=["sh", "-c", probe, str(seen["first"])],
    )  # fmt: skip
    tmux.add_window_argv(
        session="rub_demo_api", window="c2", cwd=tmp_path,
        argv=["sh", "-c", probe, str(seen["c2"])],
    )  # fmt: skip
    for out in seen.values():
        assert _wait(lambda out=out: out.exists() and out.read_text() != "")
        assert out.read_text() == "unset"
