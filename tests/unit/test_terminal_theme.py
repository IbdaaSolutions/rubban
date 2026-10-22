from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from rubban.service import terminal as term_mod
from rubban.service.terminal import TERMINAL_THEME, TerminalProxy

TOKENS = Path(__file__).resolve().parents[2] / "board" / "src" / "theme" / "tokens.css"


def test_the_terminal_uses_the_boards_terminal_tokens() -> None:
    """Constitution XII: one source of colour. ttyd gets its theme from the service, so the
    service's copy must equal the board's --terminal-* tokens."""
    css = TOKENS.read_text(encoding="utf-8")
    tokens = dict(re.findall(r"--terminal-(bg|ink|cursor):\s*(#[0-9a-fA-F]{6})", css))
    theme = json.loads(TERMINAL_THEME)
    assert theme == {
        "background": tokens["bg"],
        "foreground": tokens["ink"],
        "cursor": tokens["cursor"],
    }


def test_ttyd_gets_the_dom_renderer_and_the_boards_client_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """010 T033 (MEASURED): ttyd's default WebGL renderer drew no text at a device pixel ratio
    of 2 or 3, only coloured cells; the DOM renderer drew it at every ratio. ttyd is started
    with the DOM renderer and the board's theme and size, each as one client option."""
    seen: list[list[str]] = []

    class Proc:
        def poll(self) -> int:
            return 0  # exited at once: _spawn stops waiting for its socket

    def popen(argv: list[str], **_kw: object) -> Proc:
        seen.append(argv)
        return Proc()

    monkeypatch.setattr(term_mod.shutil, "which", lambda _name: "ttyd")
    monkeypatch.setattr(term_mod.subprocess, "Popen", popen)
    launch = SimpleNamespace(
        id="L1", kind="member_session", tmux_session="rub_x", tmux_window="claude"
    )
    asyncio.run(TerminalProxy(tmp_path / "run", 15)._spawn(cast(Any, launch)))  # pyright: ignore[reportPrivateUsage]
    (argv,) = seen
    view = term_mod.tmux.view_argv("rub_x", "claude")
    assert argv[-len(view) :] == view
    ttyd = argv[: -len(view)]  # tmux's own -t names the session: not a client option
    options = [ttyd[i + 1] for i, a in enumerate(ttyd) if a == "-t"]
    assert options == [f"theme={TERMINAL_THEME}", "fontSize=14", "rendererType=dom"]
