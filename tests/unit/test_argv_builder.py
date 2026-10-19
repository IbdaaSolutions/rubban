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


def test_missing_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(argv_mod.ClaudeMissingError):
        argv_mod.build(name="api", settings_file=Path("/x"))


def test_builder_signature_has_no_permission_parameter() -> None:
    import inspect

    params = set(inspect.signature(argv_mod.build).parameters)
    assert params == {"name", "settings_file", "model"}
