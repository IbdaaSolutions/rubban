"""Lead lifecycle: on by default, skippable, startable and stoppable on its own (FR-012a)."""

from __future__ import annotations

import json
from pathlib import Path

from rubban import paths
from rubban.launch import tmux
from tests.integration.test_up_down import env, invoke, wait, write_ws  # noqa: F401 (fixture)


def lead_state() -> str:
    return json.loads(invoke("status", "--json")[1])["lead"]["state"]


def test_lead_default_skip_and_standalone(env: paths.Locations, tmp_path: Path) -> None:  # noqa: F811
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0

    assert invoke("up", "--no-lead")[0] == 0
    assert tmux.find("rub_demo_lead") is None
    assert lead_state() == "not_running"

    assert invoke("lead", "start")[0] == 0
    assert tmux.find("rub_demo_lead") is not None
    assert lead_state() == "running"
    assert tmux.find("rub_demo_api") is not None  # members untouched

    assert invoke("lead", "stop")[0] == 0
    assert tmux.find("rub_demo_lead") is None
    assert tmux.find("rub_demo_api") is not None
    assert lead_state() == "not_running"
    invoke("down")


def test_lead_disabled_in_config(env: paths.Locations, tmp_path: Path) -> None:  # noqa: F811
    _root, f = write_ws(tmp_path)
    f.write_text(f.read_text().replace("[[members]]", "[lead]\nenabled = false\n\n[[members]]", 1))
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("up")[0] == 0
    assert tmux.find("rub_demo_lead") is None
    assert lead_state() == "not_running"
    invoke("down")


def test_lead_started_by_default(env: paths.Locations, tmp_path: Path) -> None:  # noqa: F811
    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    code, out = invoke("up")
    assert code == 0, out
    assert tmux.find("rub_demo_lead") is not None
    assert wait(lambda: lead_state() == "running")
    invoke("down")
    assert tmux.find("rub_demo_lead") is None


def test_dead_lead_is_restarted(env: paths.Locations, tmp_path: Path) -> None:  # noqa: F811
    import subprocess

    _root, f = write_ws(tmp_path)
    assert invoke("init", "--from", str(f))[0] == 0
    assert invoke("up")[0] == 0
    # The lead's claude exits; tmux keeps the dead pane (remain-on-exit).
    import os

    sock = os.environ["RUBBAN_TMUX_SOCKET"]
    subprocess.run(
        ["tmux", "-L", sock, "respawn-pane", "-k", "-t", "=rub_demo_lead:=claude", "exit 0"],
        check=True,
    )
    assert wait(lambda: tmux.claude_dead("rub_demo_lead"))
    code, out = invoke("lead", "start")
    assert code == 0 and "started" in out, out
    assert not tmux.claude_dead("rub_demo_lead")
    invoke("down")
