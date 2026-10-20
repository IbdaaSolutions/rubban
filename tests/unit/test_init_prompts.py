from __future__ import annotations

import importlib

import pytest

# The module, not the `rub init` command function the package re-exports under the same name.
init = importlib.import_module("rubban.cli.init")


def test_a_refused_bypass_command_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    """akhiq T090 cycle 6 I2: interactive init names the real reason, not the window-name rule."""
    answers = iter([True, False])
    prompts = iter(["side", "claude --dangerously" + "-skip-permissions"])
    warned: list[str] = []
    monkeypatch.setattr(init.typer, "confirm", lambda *_a, **_k: next(answers))
    monkeypatch.setattr(init.typer, "prompt", lambda *_a, **_k: next(prompts))
    monkeypatch.setattr(init, "warn", lambda key, **_k: warned.append(key))
    assert init.ask_commands() == []
    assert warned == ["cli:init.member.command_bypass"]


def test_status_tolerates_a_missing_or_damaged_settings_file(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """akhiq T090 cycle 7 W4: `rub status --show-config` never crashes on a settings file."""
    from rubban.cli.session import excluded_paths

    good = tmp_path / "s.json"
    good.write_text('{"claudeMdExcludes": ["/a/CLAUDE.md"]}')
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert excluded_paths(str(good)) == ["/a/CLAUDE.md"]
    assert excluded_paths(str(tmp_path / "gone.json")) == []
    assert excluded_paths(str(bad)) == []
    assert excluded_paths(None) == []


def test_ticks_move_wrap_toggle_and_tick_all() -> None:
    from rubban.cli.picker import Ticks

    t = Ticks(3)
    assert not t.press("\x1b[A") and t.cursor == 2  # up from the top wraps
    t.press(" ")
    t.press("\x1b[B")
    t.press(" ")
    assert t.ticked == {0, 2}
    t.press(" ")  # untick
    assert t.ticked == {2}
    t.press("a")
    assert t.ticked == {0, 1, 2}
    t.press("a")
    assert t.ticked == set()
    assert t.press("\r")


def test_frame_scrolls_to_the_pointer_and_cuts_to_width() -> None:
    from rubban.cli.picker import Ticks, frame

    labels = [f"folder-{i}" for i in range(20)]
    t = Ticks(20, cursor=15, ticked={15})
    lines = frame(labels, t, "hint", width=12, height=6)
    assert len(lines) == 5 and lines[-1] == "hint"
    assert any(line.startswith("> [x] fold") for line in lines)
    assert all(len(line) <= 11 for line in lines)
    done = frame(["a\nnote", "x" * 30], Ticks(2, ticked={0}), None, width=12, height=6)
    assert done == ["  [x] a", "      note", "  [ ] " + "x" * 30]  # the kept list is never cut


def _columns(text: str) -> int:
    """Terminal columns, counted independently of the picker: wide/fullwidth 2, combining 0."""
    import unicodedata

    return sum(
        0 if unicodedata.combining(ch) else 2 if unicodedata.east_asian_width(ch) in "WF" else 1
        for ch in text
    )


def test_frame_cuts_by_display_width_not_characters() -> None:
    """A CJK label takes two columns per character: cut by characters it would wrap and the
    redraw (which moves up one line per frame line) would fall out of step."""
    from rubban.cli.picker import Ticks, frame

    wide = "フォルダ" * 10
    lines = frame([wide, "api"], Ticks(2), "hint", width=20, height=10)
    assert all(_columns(line) <= 19 for line in lines), [(_columns(x), x) for x in lines]
    assert lines[0].endswith("…") and lines[0].startswith("> [ ] フォ")
    accented = "é" * 5  # five columns, ten code points: fits, nothing is cut
    lines = frame([accented], Ticks(1), "hint", width=12, height=10)
    assert lines[0] == "> [ ] " + accented


def test_an_empty_list_confirms_nothing_without_touching_the_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io

    from rubban.cli import picker

    t = picker.Ticks(0)
    for key in ("\x1b[A", "\x1b[B", " ", "a"):
        assert not t.press(key)
    assert (t.cursor, t.ticked) == (0, set()) and t.press("\r")
    import termios

    monkeypatch.setattr(termios, "tcgetattr", lambda _fd: pytest.fail("terminal touched"))
    out = io.StringIO()
    assert picker.tick([], "hint", fd=-1, out=out) == []
    assert out.getvalue() == ""


def test_tick_reads_real_keys_from_a_terminal() -> None:
    """Arrow keys arrive as escape sequences on a real tty; space ticks, Enter confirms."""
    import io
    import pty

    from rubban.cli.picker import tick

    leader, follower = pty.openpty()
    try:
        os_write = __import__("os").write
        os_write(leader, b"\x1b[B \x1b[B \x1b[A \r")  # tick 2nd and 3rd, untick 2nd
        assert tick(["a", "b", "c"], "hint", fd=follower, out=io.StringIO()) == [2]
    finally:
        for fd in (leader, follower):
            __import__("os").close(fd)


def test_init_ticks_members_in_a_terminal_and_asks_numbers_otherwise(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    for repo in ("api", "web"):
        (tmp_path / "root" / repo / ".git").mkdir(parents=True)
    monkeypatch.setenv("RUBBAN_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("RUBBAN_STATE_DIR", str(tmp_path / "state"))
    asked: list[str] = []
    monkeypatch.setattr(init, "ask_member", lambda path, name, _t: asked.append(name) or object())
    monkeypatch.setattr(init.typer, "confirm", lambda *_a, **_k: False)
    monkeypatch.setattr(init, "save", lambda *_a: tmp_path / "saved.toml")
    monkeypatch.setattr(init.cfg, "Workspace", lambda **_k: None)

    monkeypatch.setattr(init.picker, "interactive", lambda: True)
    seen: list[list[str]] = []
    monkeypatch.setattr(init.picker, "tick", lambda labels, _h: seen.append(labels) or [1])
    monkeypatch.setattr(init.typer, "prompt", lambda *_a, **_k: pytest.fail("typed numbers"))
    init.run_init(tmp_path / "root", "one", None)
    assert asked == ["web"] and seen[0][0].startswith("api")

    monkeypatch.setattr(init.picker, "interactive", lambda: False)
    monkeypatch.setattr(init.picker, "tick", lambda *_a: pytest.fail("picker without a tty"))
    monkeypatch.setattr(init.typer, "prompt", lambda *_a, **_k: "1")
    init.run_init(tmp_path / "root", "two", None)
    assert asked == ["web", "api"]
