"""T076 / FR-070: a new catalogue folder becomes an active locale with no code change."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from rubban import messages
from rubban.service.app import active_locales


def test_new_locale_folder_is_discovered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "i18n"
    shutil.copytree(messages.catalogue_root(), root)
    xx = root / "xx"
    shutil.copytree(root / "en", xx)
    (xx / "_meta.json").write_text(json.dumps({"dir": "ltr", "native_name": "Test"}))
    monkeypatch.setenv("RUBBAN_I18N_DIR", str(root))
    codes = {loc["code"] for loc in active_locales()}
    assert "xx" in codes and {"en", "ar"} <= codes
