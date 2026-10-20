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
    assert not any(a.startswith("--remote-control") for a in argv)  # off unless chosen (D-27)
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
        "brief_file", "brief_docs", "worktree", "remote_control",
    }  # fmt: skip


def test_remote_control_title_is_one_argument_and_never_blank(fake_claude_bin: Path) -> None:
    """D-27 (on / off / titled for every launch kind: tests/safety/test_launch_modes.py). A title
    chosen for this launch (docs: remote-control, session names) is one argument, and --name
    stays the member, its messaging address."""
    titled = argv_mod.build(name="api", settings_file=Path("/x/s.json"),
                            remote_control=" Reel review; rm -rf ~ ")  # fmt: skip
    assert "--remote-control=Reel review; rm -rf ~" in titled and "--name=api" in titled
    # A blank title falls back to the session's name, never an empty "--remote-control=".
    for blank in ("", "   ", "\t"):
        argv = argv_mod.build(name="api", settings_file=Path("/x/s.json"), remote_control=blank)
        rc = [a for a in argv if a.startswith("--remote-control")]
        assert rc == ([] if blank == "" else ["--remote-control=api"]), (blank, argv)


@pytest.mark.parametrize(
    ("title", "problem"),
    [
        ("  Reel review  ", None),
        ("a-b", None),  # a dash inside is fine
        ("   ", "rc_name_empty"),
        ("x" * (argv_mod.REMOTE_CONTROL_NAME_MAX + 1), "rc_name_too_long"),
        ("two\nlines", "rc_name_invalid"),
        ("tab\there", "rc_name_invalid"),
        ("esc\x1b[2J", "rc_name_invalid"),
        (" --settings=/x", "rc_name_invalid"),  # never looks like an option, even after trimming
    ],
)
def test_remote_control_name_problem(title: str, problem: str | None) -> None:
    assert argv_mod.remote_control_name_problem(title) == problem


@pytest.mark.parametrize(
    ("project", "member", "lead", "expect_member", "expect_lead"),
    [
        (True, None, None, (True, "project"), (True, "project")),
        (True, False, None, (False, "member"), (True, "project")),
        (False, True, False, (True, "member"), (False, "lead")),
        (False, None, True, (False, "project"), (True, "lead")),
    ],
)
def test_remote_control_precedence(
    tmp_path: Path,
    project: bool,
    member: bool | None,
    lead: bool | None,
    expect_member: tuple[bool, str],
    expect_lead: tuple[bool, str],
) -> None:
    """The member's (or the lead's) own setting over the project's. A one-off launch choice
    overrides both (test_conversations.py)."""
    from rubban.config import models as cfg

    ws = cfg.Workspace.model_validate({
        "name": "demo", "root": str(tmp_path), "remote_control": project,
        "lead": {"remote_control": lead},
        "members": [{"name": "api", "path": str(tmp_path / "api"), "remote_control": member}],
    })  # fmt: skip
    assert ws.remote_control_for("api") == expect_member
    assert ws.remote_control_for(None) == expect_lead


def test_remote_control_is_off_by_default_and_stays_out_of_the_file(tmp_path: Path) -> None:
    from rubban.config import models as cfg

    default = cfg.Workspace.model_validate(
        {"name": "demo", "root": str(tmp_path), "members": [{"name": "api", "path": str(tmp_path)}]}
    )
    assert default.remote_control is False
    assert default.remote_control_for("api") == default.remote_control_for(None) == (
        False, "project",
    )  # fmt: skip
    dumped = cfg.dump_workspace(default).splitlines()
    assert not any(line.startswith("remote_control") for line in dumped)  # a default stays out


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
