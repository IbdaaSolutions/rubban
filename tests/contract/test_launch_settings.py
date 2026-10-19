"""contracts/hook-ingest.md: the generated --settings file."""

from __future__ import annotations

import json
import stat
from pathlib import Path

from rubban import paths
from rubban.launch import settings


def test_settings_file_matches_contract(locs: paths.Locations) -> None:
    excl = [Path("/w/CLAUDE.md"), Path("/w/CLAUDE.local.md")]
    target = settings.write(locs, workspace="demo", member="api", excludes=excl, token="t0k")
    data = json.loads(target.read_text())
    assert set(data) == {"claudeMdExcludes", "hooks"}  # nothing else: no permissions, no inbound
    assert data["claudeMdExcludes"] == ["/w/CLAUDE.md", "/w/CLAUDE.local.md"]
    assert set(data["hooks"]) == set(settings.EVENTS)
    assert len(settings.EVENTS) == 12
    for event, matchers in data["hooks"].items():
        assert len(matchers) == 1, event
        (hook,) = matchers[0]["hooks"]
        assert hook["type"] == "command"
        assert hook["async"] is True
        assert "rubban.hookfwd" in hook["command"]
        assert str(locs.ingest_socket) in hook["command"]
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert target.is_relative_to(locs.state)


def test_settings_never_contain_permission_keys(locs: paths.Locations) -> None:
    text = settings.write(
        locs, workspace="demo", member="api", excludes=[], token="t0k"
    ).read_text()
    for forbidden in ("permissions", "crossSessionInbound", "defaultMode", "bypass", "allow"):
        assert forbidden not in text
