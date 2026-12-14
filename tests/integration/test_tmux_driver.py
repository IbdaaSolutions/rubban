from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from rubban import paths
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


def test_rubban_sessions_and_their_viewers_scroll_with_the_mouse(  # 010 T064, FR-020
    tmux_socket: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A wheel, trackpad or swipe over a session's terminal scrolls back through its output:
    tmux's ``mouse`` is on as a SESSION option of every session Rubban creates (the partner
    server's too) and of each viewer's grouped session, whose own options are what an attached
    client uses. Never global: the user's other sessions keep tmux's default."""
    import os

    tmux.create_session(
        name="rub_demo_api", workspace="demo", member="api", cwd=tmp_path,
        window="claude", argv=["sleep", "30"],
    )  # fmt: skip
    subprocess.run(["tmux", "-L", tmux_socket, "new-session", "-d", "-s", "theirs", "sleep 30"],
                   check=True)  # fmt: skip

    def mouse(sock: str, *where: str) -> str:
        out = subprocess.run(
            ["tmux", "-L", sock, "-f", os.devnull, "show-options", *where, "-v", "mouse"],
            capture_output=True, text=True, check=True,
        )  # fmt: skip
        return out.stdout.strip()

    assert mouse(tmux_socket, "-t", "rub_demo_api") == "on"
    assert mouse(tmux_socket, "-t", "theirs") == ""  # the user's session: untouched
    assert mouse(tmux_socket, "-g") == "off"  # never set globally
    try:
        with tmux.partner_server():
            tmux.create_session(
                name="rub_demo_api_sh", workspace="demo", member="api", cwd=tmp_path,
                window="sh", argv=["sleep", "30"],
            )  # fmt: skip
        assert mouse(tmux.partner_socket(), "-t", "rub_demo_api_sh") == "on"
        assert mouse(tmux.partner_socket(), "-g") == "off"
        # A viewer's grouped session turns it on for itself, in the same command that makes it.
        view = tmux.view_argv("rub_demo_api")
        made = view.index("new-session")
        steps = " ".join(view[made:]).split(" ; ")
        assert "set-option mouse on" in steps
    finally:  # the partner server goes even when an assertion fails
        subprocess.run(["tmux", "-L", tmux.partner_socket(), "kill-server"], check=False,
                       capture_output=True)  # fmt: skip


def test_sessions_never_inherit_a_remote_control_id(
    tmux_socket: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Measured (002 research F-rc): a hook saw the launching shell's own Remote Control id,
    inherited through the environment. Rubban's Claude windows start without it, whatever the
    tmux server or the launching process carries. Nor with TMUX_PANE: a user's terminal-status
    hook that sees it waits for a terminal on the pane, and none is attached (measured
    2026-10-31). TMUX stays: Claude Code registers for messages between sessions only with it."""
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
    probe = (
        'printf %s "${CLAUDE_CODE_BRIDGE_SESSION_ID-unset}${TMUX_PANE-}${TMUX:++tmux}" > "$0";'
        " sleep 30"
    )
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
        assert out.read_text() == "unset+tmux"


def test_partner_shells_live_on_their_own_tmux_server(  # 007 review P1
    tmux_socket: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, locs: paths.Locations
) -> None:
    """A member's web terminal is a tmux client of the main server, so anyone it is shared with
    could type ``Ctrl-b :`` then ``switch-client -t <partner>``. Partner shells run on a server
    of their own: the main server never lists, finds or switches to them, and its kill and
    list calls never see them; the partner's own calls reach only them."""
    import os

    from rubban.config import models as cfg
    from rubban.launch import partner
    from rubban.store import db

    monkeypatch.setenv("SHELL", "/bin/sh")
    api = tmp_path / "ws" / "api"  # beside Rubban's folders, never around them
    api.mkdir(parents=True)
    ws = cfg.Workspace.model_validate(
        {"name": "demo", "root": str(api.parent), "members": [{"name": "api", "path": str(api)}]}
    )  # fmt: skip
    cfg.save_workspace(locs, ws)  # a partner shell reads the project file as it is (012 FR-015)
    tmux.create_session(
        name="rub_demo_api", workspace="demo", member="api", cwd=api,
        window="claude", argv=["sleep", "30"],
    )  # fmt: skip
    conn = db.connect(locs.database)
    partner.open_shell(locs, conn, ws, ws.members[0])
    name = partner.session_name("demo", "api")
    main = ["tmux", "-L", tmux_socket, "-f", os.devnull]
    # What a member terminal's client could reach: only the main server's sessions.
    listed = subprocess.run([*main, "list-sessions", "-F", "#{session_name}"],
                            capture_output=True, text=True, check=True).stdout.split()  # fmt: skip
    assert listed == ["rub_demo_api"]
    own = ["tmux", "-L", tmux.partner_socket(), "-f", os.devnull]
    assert tmux.partner_socket() != tmux_socket
    r = subprocess.run([*main, "has-session", "-t", f"={name}"], capture_output=True, text=True)
    assert r.returncode != 0 and "can't find session" in r.stderr, r.stderr
    # A client attached to the member's session (as its web terminal is) types the commands.
    typed = f"switch-client -t ={name}\nlist-sessions -F '#{{session_name}}'\n"
    r = subprocess.run([*main, "-C", "attach-session", "-t", "=rub_demo_api"], input=typed,
                       capture_output=True, text=True, timeout=10)  # fmt: skip
    assert f"can't find session: {name}" in r.stdout, r.stdout
    assert name not in r.stdout.replace(f"can't find session: {name}", ""), r.stdout
    assert subprocess.run([*own, "has-session", "-t", f"={name}"]).returncode == 0
    assert [s.name for s in tmux.list_sessions()] == ["rub_demo_api"]
    assert tmux.find(name) is None
    # The partner terminal's viewer is on the partner server; a member's on the main one.
    with tmux.on_server("partner"):
        view = tmux.control_argv(name, "sh", "rubview_x")
    assert view[view.index("-L") + 1] == tmux.partner_socket()
    member = tmux.control_argv("rub_demo_api", "claude", "rubview_x")
    assert member[member.index("-L") + 1] == tmux_socket
    assert partner.open_shell(locs, conn, ws, ws.members[0]).reused  # found where it lives
    # kill_owned (project stop) covers both servers; the member's kill never the partner's.
    assert not tmux.kill_session(name, "demo")
    assert subprocess.run([*own, "has-session", "-t", f"={name}"]).returncode == 0
    # ``rub down`` and project Stop: an untagged viewer grouped with the shell (a web
    # terminal's) shares its window, so it goes too, or the shell would outlive the stop.
    subprocess.run([*own, "new-session", "-d", "-t", f"={name}"], check=True)
    assert sorted(tmux.kill_owned("demo")) == sorted(["rub_demo_api", name])
    assert subprocess.run([*own, "has-session", "-t", f"={name}"],
                          capture_output=True).returncode != 0  # fmt: skip
    left = subprocess.run([*own, "list-sessions", "-F", "#{session_name}"],
                          capture_output=True, text=True).stdout.split()  # fmt: skip
    assert left == []


# --- 009: the rub consoles' server (research C1, C2) ----------------------------------------------

# The only key bindings a console's viewer has: scrolling back and leaving it (console.tmux.conf).
CONSOLE_KEYS = {
    ("root", "WheelUpPane"): "copy-mode -e",
    ("copy-mode", "WheelUpPane"): "send-keys -X -N 5 scroll-up",
    ("copy-mode", "WheelDownPane"): "send-keys -X -N 5 scroll-down",
    ("copy-mode", "PPage"): "send-keys -X page-up",
    ("copy-mode", "NPage"): "send-keys -X page-down",
    ("copy-mode", "Up"): "send-keys -X scroll-up",
    ("copy-mode", "Down"): "send-keys -X scroll-down",
    ("copy-mode", "q"): "send-keys -X cancel",
    ("copy-mode", "Escape"): "send-keys -X cancel",
    ("copy-mode", "C-c"): "send-keys -X cancel",
}


def console_keys(server: list[str]) -> dict[tuple[str, str], str]:
    out = subprocess.run([*server, "list-keys"], capture_output=True, text=True, check=True).stdout
    keys: dict[tuple[str, str], str] = {}
    for line in out.splitlines():
        words = line.split(None, 4)  # bind-key -T <table> <key> <command…>
        keys[(words[2], words[3])] = words[4].strip()
    return keys


def test_console_server_has_no_way_to_a_shell(tmux_socket: str, tmp_path: Path) -> None:
    """009 C1/C2: a console's program runs with no shell above it, on a server of its own whose
    only keys scroll back; the default shell exits at once and copy mode pipes to nothing. A user
    tmux.conf (RUBBAN_TMUX_CONF) is never read there."""
    tmux.create_console(name="rubcon_a", cwd=tmp_path, argv=["sleep", "30"],
                        env={"EDITRC": os.devnull})  # fmt: skip
    server = ["tmux", "-L", tmux.console_socket(), "-f", os.devnull]
    assert tmux.console_socket() not in (tmux_socket, tmux.partner_socket())
    pane = tmux.console_pane("rubcon_a")
    assert pane is not None and pane[1] > 1_700_000_000  # wall-clock seconds (C16)
    # Right after the fork the pane's process may still be the server's copy, not yet "sleep"
    # (MEASURED on CI, Linux tmux 3.6): read it until it has become the program.
    parent: list[str] = []
    for _ in range(50):
        ps = subprocess.run(["ps", "-o", "ppid=,command=", "-p", str(pane[0])],
                            capture_output=True, text=True, check=True)  # fmt: skip
        parent = ps.stdout.split(None, 1)
        if parent[1].strip() == "sleep 30":
            break
        time.sleep(0.05)
    assert parent[1].strip() == "sleep 30"
    shown = subprocess.run(["ps", "-o", "command=", "-p", parent[0]],
                           capture_output=True, text=True, check=True).stdout  # fmt: skip
    assert "tmux" in shown, shown  # the server itself, not "sh -c"
    assert console_keys(server) == CONSOLE_KEYS
    show = lambda *a: subprocess.run([*server, "show-options", "-gv", *a],  # noqa: E731
                                     capture_output=True, text=True).stdout.strip()  # fmt: skip
    assert (show("default-shell"), show("copy-command"), show("prefix")) == (
        "/usr/bin/false", "", "None")  # fmt: skip
    env = subprocess.run([*server, "show-environment", "-t", "rubcon_a", "EDITRC"],
                         capture_output=True, text=True).stdout.strip()  # fmt: skip
    assert env == f"EDITRC={os.devnull}"
    # A second console re-reads the configuration: still exactly the same keys.
    tmux.create_console(name="rubcon_b", cwd=tmp_path, argv=["sleep", "30"], env={})
    assert console_keys(server) == CONSOLE_KEYS
    assert sorted(tmux.console_sessions()) == ["rubcon_a", "rubcon_b"]
    assert tmux.list_sessions() == [] and tmux.kill_owned("_console") == []  # main untouched
    with pytest.raises(tmux.TmuxError):
        tmux.create_console(name="rubcon_a", cwd=tmp_path, argv=["sleep", "1"], env={})
    with pytest.raises(ValueError):  # one word would run through the default shell
        tmux.create_console(name="rubcon_c", cwd=tmp_path, argv=["cat"], env={})
    tmux.kill_console("rubcon_a")
    assert tmux.console_sessions() == ["rubcon_b"] and tmux.console_pane("rubcon_a") is None


def test_console_keys_check_fails_on_a_planted_binding(tmux_socket: str, tmp_path: Path) -> None:
    """Known-bad (Constitution workflow): one binding more than the scroll keys fails the check."""
    del tmux_socket
    tmux.create_console(name="rubcon_x", cwd=tmp_path, argv=["sleep", "30"], env={})
    server = ["tmux", "-L", tmux.console_socket(), "-f", os.devnull]
    subprocess.run([*server, "bind-key", "-T", "root", "F1", "new-window"], check=True)
    assert console_keys(server) != CONSOLE_KEYS
