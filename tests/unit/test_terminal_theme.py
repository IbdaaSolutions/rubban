from __future__ import annotations

import json
import re
from pathlib import Path

from rubban.service.terminal import TERMINAL_THEME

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
