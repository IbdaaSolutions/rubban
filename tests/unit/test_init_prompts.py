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
