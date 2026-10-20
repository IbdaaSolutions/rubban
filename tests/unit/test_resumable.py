"""SC-007 / FR-013 / research R6: resumability is a labelled candidate signal from a stat-only
check of Claude Code's documented transcript place; never "available" when it cannot be."""

from __future__ import annotations

import builtins
import os
from pathlib import Path

import pytest

from rubban.launch import resumable
from rubban.store import repo

SID = "01a15668-eac2-72fe-afa0-c2183fec0a5e"
OK = (2, 1, 304)


def conv(folder: Path, *, sid: str | None = SID, failed: str | None = None) -> repo.Conversation:
    return repo.Conversation(
        id="c", workspace="demo", member="api", folder=str(folder), worktree=None, title="",
        title_source="first_message", state="stopped", start_mode="normal", origin="new",
        origin_id=None, claude_session_id=sid, bound_at=None, bound_source=None,
        brief_revision_started=None, created_at="", last_activity_at="", pruned_at=None,
        resume_failed=failed,
    )  # fmt: skip


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "claude-config"
    (config / "projects").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    return config


def transcript(home: Path, folder: Path, sid: str = SID) -> Path:
    p = resumable.transcript_path(folder, sid, home)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def test_available_only_for_a_non_empty_readable_file(home: Path, tmp_path: Path) -> None:
    folder = tmp_path / "w" / "api"
    folder.mkdir(parents=True)
    transcript(home, folder).write_text("{}\n")
    assert resumable.check(conv(folder), OK) == resumable.Resumable("available", None)


@pytest.mark.parametrize(
    ("setup", "reason"),
    [("missing", "expired"), ("empty", "expired"), ("directory", "expired"),
     ("unreadable", "expired")],
)  # fmt: skip
def test_no_when_the_file_cannot_serve(home: Path, tmp_path: Path, setup: str, reason: str) -> None:
    folder = tmp_path / "w" / "api"
    folder.mkdir(parents=True)
    p = transcript(home, folder)
    if setup == "empty":
        p.write_text("")
    elif setup == "directory":
        p.mkdir()
    elif setup == "unreadable":
        p.write_text("{}\n")
        p.chmod(0)
    try:
        assert resumable.check(conv(folder), OK) == resumable.Resumable("no", reason)
    finally:
        if p.is_file():
            p.chmod(0o600)


def test_never_bound_version_and_failed(home: Path, tmp_path: Path) -> None:
    folder = tmp_path / "api"
    folder.mkdir()
    transcript(home, folder).write_text("{}\n")
    assert resumable.check(conv(folder, sid=None), OK) == resumable.Resumable("no", "never_bound")
    assert resumable.check(conv(folder), (2, 1, 303)) == resumable.Resumable("no", "version")
    assert resumable.check(conv(folder), None) == resumable.Resumable("no", "version")
    failed = conv(folder, failed="exited_at_once")
    assert resumable.check(failed, OK) == resumable.Resumable("no", "failed")


def test_unknown_when_the_projects_folder_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "nowhere"))
    folder = tmp_path / "api"
    folder.mkdir()
    assert resumable.check(conv(folder), OK) == resumable.Resumable("unknown", None)


def test_real_path_and_config_dir_are_honoured(home: Path, tmp_path: Path) -> None:
    real = tmp_path / "real" / "api"
    real.mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "real")
    transcript(home, real).write_text("{}\n")  # Claude Code records the real path (S6)
    assert resumable.check(conv(link / "api"), OK).value == "available"
    assert str(resumable.transcript_path(link / "api", SID, home)).startswith(str(home))


def test_the_check_never_opens_the_transcript(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import io

    folder = tmp_path / "api"
    folder.mkdir()
    transcript(home, folder).write_text("{}\n")

    def refuse(name: str):  # type: ignore[no-untyped-def]
        real = {"builtins": builtins.open, "io": io.open}.get(name)

        def guard(file: object, *a: object, **kw: object):  # type: ignore[no-untyped-def]
            if str(file).endswith(".jsonl"):
                pytest.fail(f"a transcript was opened via {name}")
            return real(file, *a, **kw)  # type: ignore[misc, call-overload]

        return guard

    def refuse_path(self: Path, *a: object, **kw: object):  # type: ignore[no-untyped-def]
        pytest.fail(f"a transcript was read: {self}")

    monkeypatch.setattr(builtins, "open", refuse("builtins"))
    monkeypatch.setattr(io, "open", refuse("io"))
    for name in ("open", "read_text", "read_bytes"):
        original = getattr(Path, name)

        def wrapped(self: Path, *a: object, _o=original, **kw: object):  # type: ignore[no-untyped-def]
            if self.suffix == ".jsonl":
                refuse_path(self)
            return _o(self, *a, **kw)

        monkeypatch.setattr(Path, name, wrapped)
    monkeypatch.setattr(os, "open", lambda *a, **k: pytest.fail("os.open used"))  # type: ignore[arg-type]
    assert resumable.check(conv(folder), OK).value == "available"


# --- the optional "another session is working here" probe (T048, research R15) ---


@pytest.mark.parametrize(
    ("stdout", "code", "expected"),
    [("[]", 0, False), ('[{"cwd": "FOLDER", "sessionId": "theirs"}]', 0, True),
     ('[{"cwd": "FOLDER", "sessionId": "ours"}]', 0, False), ("not json", 0, None),
     ("[]", 1, None), ('{"x": 1}', 0, None), ('["odd"]', 0, None)],
)  # fmt: skip
def test_agents_probe_only_ever_adds_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stdout: str, code: int, expected: bool | None
) -> None:
    import subprocess

    from rubban.launch import agents_probe

    folder = tmp_path / "api"
    folder.mkdir()
    monkeypatch.setattr(agents_probe.shutil, "which", lambda _: "/bin/claude")
    out = stdout.replace("FOLDER", str(folder))
    monkeypatch.setattr(agents_probe.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, code, out, ""))  # fmt: skip
    assert agents_probe.others_working(folder, OK, {"ours"}) is expected
    assert agents_probe.others_working(folder, (2, 1, 303), {"ours"}) is None  # too old: unknown


def test_agents_probe_timeout_is_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    from rubban.launch import agents_probe

    monkeypatch.setattr(agents_probe.shutil, "which", lambda _: "/bin/claude")

    def hang(*a: object, **k: object) -> None:
        raise subprocess.TimeoutExpired("claude", 5)

    monkeypatch.setattr(agents_probe.subprocess, "run", hang)
    assert agents_probe.others_working(tmp_path, OK, set()) is None


def test_trust_is_looked_up_where_resume_looks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With CLAUDE_CONFIG_DIR set, `rub up` and `rub init` find a trusted folder there, as resume
    does, never in ~/.claude (review W11)."""
    from rubban.cli.init import opened_before

    folder = tmp_path / "work"
    folder.mkdir()
    claude_dir = tmp_path / "claude-config"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_dir))
    assert not opened_before(folder)
    project = resumable.transcript_path(folder, "00000000-0000-4000-8000-000000000000").parent
    project.mkdir(parents=True)
    assert project.parent == claude_dir / "projects" and opened_before(folder)
