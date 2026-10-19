from __future__ import annotations

import json
from pathlib import Path

import pytest

from rubban import messages


@pytest.fixture
def catalogue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "i18n"
    (root / "en").mkdir(parents=True)
    (root / "en" / "cli.json").write_text(
        json.dumps(
            {
                "greet": "Hello {{name}}",
                "files_one": "{{count}} file",
                "files_other": "{{count}} files",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("RUBBAN_I18N_DIR", str(root))
    messages._load.cache_clear()  # pyright: ignore[reportPrivateUsage]
    return root


def test_interpolates_named_params(catalogue: Path) -> None:
    assert messages.msg("cli:greet", name="api") == "Hello api"


def test_plural_suffixes(catalogue: Path) -> None:
    assert messages.msg("cli:files", count=1) == "1 file"
    assert messages.msg("cli:files", count=3) == "3 files"


def test_missing_key_raises(catalogue: Path) -> None:
    with pytest.raises(messages.MissingMessageError):
        messages.msg("cli:nope")


def test_missing_param_raises(catalogue: Path) -> None:
    with pytest.raises(messages.MissingMessageError):
        messages.msg("cli:greet")


def test_real_catalogue_root_has_cli_namespace() -> None:
    messages._load.cache_clear()  # pyright: ignore[reportPrivateUsage]
    root = messages.catalogue_root()
    assert (root / "en" / "cli.json").is_file()
