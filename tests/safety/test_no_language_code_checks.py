"""Constitution XI: no code branches on a specific language. Direction, plurals and formats come
from locale data; adding a language never needs a code change (T078)."""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_CODE = r"""["'](?:ar|en|fa|ur|he|de|fr|es|tr|hi|ja|pt)(?:-[A-Za-z]+)?["']"""
# A literal locale code used as a decision: compared (== "ar", === 'en', case "fa":), prefix-tested
# (.startsWith("ar")), or looked up in a list/tuple/set of codes (["ar", "fa"], in ("ar", "he")).
PATTERN = re.compile(
    rf"""(?:===?|!==?|\bcase|\bin)\s*[\[({{]?\s*{_CODE}"""
    rf"""|\.(?:startsWith|includes|has|indexOf)\(\s*{_CODE}"""
    rf"""|[\[({{]\s*{_CODE}\s*,\s*{_CODE}"""
)
# Only the source catalogue's code is allowed, in one place (src/rubban/messages.py:
# SOURCE_LOCALE); the board learns it from /api/v1/locales.
ALLOWED = {REPO / "src" / "rubban" / "messages.py"}


def offenders(text: str) -> list[str]:
    return [m.group(0) for m in PATTERN.finditer(text)]


def test_scanner_catches_known_bad() -> None:
    assert len(offenders('if (lang === "ar") x\nif code == \'en\':\ncase "fa":')) == 3
    assert offenders('i18next.language.startsWith("ar")')
    assert offenders('["ar", "fa"].includes(lang)')
    assert offenders('if code in ("ar", "he"):')
    assert offenders("RTL = {'ar', 'fa'}")
    assert offenders('rtl.has("ar")')
    assert not offenders('t("lanes.working")')  # catalogue keys are not locale codes


def test_no_language_code_branches() -> None:
    files = [*(REPO / "src").rglob("*.py"), *(REPO / "board" / "src").rglob("*.ts*")]
    bad = [
        f"{f.relative_to(REPO)}: {o}"
        for f in files
        if f not in ALLOWED
        for o in offenders(f.read_text("utf-8"))
    ]
    assert files and bad == []
