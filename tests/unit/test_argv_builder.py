"""The claude command line (Constitution I, IV; gate R5)."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from rubban.launch import argv as argv_mod

FORBIDDEN = ("dangerously", "bypass", "permission-mode", "skip-permissions", "--allow")


@pytest.mark.parametrize(
    ("name", "model"),
    list(itertools.product(["api", "lead", "a-1"], [None, "opus", "sonnet"])),
)
def test_argv_shape_and_no_bypass(fake_claude_bin: Path, name: str, model: str | None) -> None:
    argv = argv_mod.build(name=name, settings_file=Path("/x/s.json"), model=model)
    assert argv[0] == str(fake_claude_bin)
    assert f"--name={name}" in argv
    assert f"--remote-control={name}" in argv
    assert "--settings=/x/s.json" in argv
    assert (f"--model={model}" in argv) == bool(model)
    joined = " ".join(argv[1:]).lower()  # argv[0] is the executable path
    assert not any(f in joined for f in FORBIDDEN)


def test_values_are_attached_so_names_cannot_become_flags(fake_claude_bin: Path) -> None:
    argv = argv_mod.build(name="api", settings_file=Path("/x/s.json"))
    assert all(a.startswith("--") and "=" in a for a in argv[1:])
    full = argv_mod.build(
        name="api", settings_file=Path("/x/s.json"), resume="o", fork=True, session_id="n",
        plan=True, brief_file=Path("/b.md"), brief_docs=Path("/d"), worktree="w",
    )  # fmt: skip
    assert all(a.startswith("--") and ("=" in a or a == "--fork-session") for a in full[1:])
    assert "--resume=o" in full and "--session-id=n" in full and "--worktree=w" in full


def test_missing_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(argv_mod.ClaudeMissingError):
        argv_mod.build(name="api", settings_file=Path("/x"))


def test_builder_signature_has_no_permission_parameter() -> None:
    import inspect

    params = set(inspect.signature(argv_mod.build).parameters)
    # "plan" is the one mode it can express (tests/safety/test_launch_modes.py).
    assert params == {
        "name", "settings_file", "model", "session_id", "resume", "fork", "plan",
        "brief_file", "brief_docs", "worktree",
    }  # fmt: skip


def test_tmux_never_hangs_and_always_speaks_utf8(monkeypatch: pytest.MonkeyPatch) -> None:
    """akhiq T090 cycle 4 W8/W9: every tmux call has a timeout and UTF-8 text."""
    import subprocess

    from rubban.launch import tmux

    seen: list[dict[str, object]] = []

    def fake(argv: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        seen.append(kw)
        raise subprocess.TimeoutExpired(argv, 10)

    monkeypatch.setattr(tmux.subprocess, "run", fake)
    with pytest.raises(tmux.TmuxError):
        tmux.paste("s", "مرحبا")
    assert tmux.capture("s", "claude") is None  # a hung tmux reads as "could not read"
    assert all(k["timeout"] and k["encoding"] == "utf-8" for k in seen)
