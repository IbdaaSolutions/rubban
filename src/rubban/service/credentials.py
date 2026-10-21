"""What Rubban refuses to read or serve because it may hold credentials (Principle I; 004
research P5.4, 007 research W9.2). Shared by the files route (``files``) and Memory (``memory``).

Rubban never looks at a credential folder or file, not even to compare it: no ``stat``,
``lstat`` or ``realpath`` of one. Everything here is decided from names and from the text of a
file Rubban was going to serve anyway:

- **path rules** (``protected_path``, case-insensitively, as macOS volumes are): a path is
  refused when one of its components is a keychains folder (``Keychains``) or a keychain
  (``*.keychain``, ``*.keychain-db``), or when it is, or lies under, the user's Claude Code
  config folder (``~/.claude``, and ``CLAUDE_CONFIG_DIR`` when set), ``~/Library/Keychains``,
  ``~/.ssh``, ``~/.aws`` or ``~/.gnupg``, compared as spelled (its parent resolved, never the
  folder itself);
- **name rules** (``credential_name``, case-insensitively): ``credentials.json``,
  ``token.json``, ``id_*``, ``*.pem``, ``*.key``, ``*.p12``, ``*.pfx``, ``*.keychain``,
  ``*.keychain-db``; the files route also refuses every hidden component (``files.parts_of``);
- **content rules** (``verdict``): a Claude Code credential JSON key (escaped or not) or an
  ``sk-ant-`` token anywhere in what is read; JSON that cannot be read whole fails closed where
  asked (``fail_closed``), with its own code (``TOO_LARGE``), never mistaken for credentials.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Final

from rubban.launch import resumable

CREDENTIALS: Final = "credentials"
TOO_LARGE: Final = "too_large"

# --- names and paths ---------------------------------------------------------------------------

CREDENTIAL_NAMES: Final = frozenset({"credentials.json", "token.json"})
KEYCHAIN_SUFFIXES: Final = (".keychain", ".keychain-db")
CREDENTIAL_SUFFIXES: Final = (".pem", ".key", ".p12", ".pfx", *KEYCHAIN_SUFFIXES)
KEYCHAINS_FOLDER: Final = "keychains"


def credential_name(name: str) -> bool:
    """A file name that looks like a key, a token or a keychain, in any case."""
    low = name.casefold()
    return low in CREDENTIAL_NAMES or low.endswith(CREDENTIAL_SUFFIXES) or low.startswith("id_")


def protected_component(name: str) -> bool:
    """A path component that is a keychains folder or a keychain, in any case."""
    low = name.casefold()
    return low == KEYCHAINS_FOLDER or low.endswith(KEYCHAIN_SUFFIXES)


def _spelled(path: Path) -> str:
    """``path`` absolute, its parent resolved and its own name as written: the folder itself is
    never looked at (no stat of a credential folder, Principle I)."""
    absolute = os.path.abspath(path)
    parent, name = os.path.split(absolute)
    return os.path.join(os.path.realpath(parent), name).casefold()


def protected_folders() -> tuple[str, ...]:
    """The user's Claude config, keychains and keys, as spelled (casefolded)."""
    home = Path.home()
    folders = (home / ".claude", resumable.claude_home(), home / "Library" / "Keychains",
               home / ".ssh", home / ".aws", home / ".gnupg")  # fmt: skip
    return tuple(dict.fromkeys(_spelled(f) for f in folders))


def protected_path(path: str, folders: tuple[str, ...]) -> bool:
    """``path`` (absolute, no link in it) is a protected folder, lies under one of
    ``folders`` (``protected_folders``) or has a keychain component, in any case."""
    low = os.path.normpath(path).casefold()
    if any(protected_component(part) for part in low.split(os.sep) if part):
        return True
    return any(low == f or low.startswith(f.rstrip(os.sep) + os.sep) for f in folders)


# --- content -----------------------------------------------------------------------------------

# Claude Code's credential JSON keys (case-sensitive) and its token shape: text that looks like
# them is never served, whatever the file is called.
CREDENTIAL_KEYS: Final = frozenset(
    {"accessToken", "refreshToken", "claudeAiOauth", "apiKey", "primaryApiKey"}
)
_KEY_RE: Final = re.compile(
    rb'"(?:' + b"|".join(re.escape(k.encode()) for k in sorted(CREDENTIAL_KEYS)) + rb')"\s*:'
)
_TOKEN_RE: Final = re.compile(rb"sk-ant-[A-Za-z0-9_-]{20,}")
# A JSON string escape of one ASCII character (``\u0061``, ``\/``): a key spelled with them
# names the same key once read, so the scan reads them first.
_ESCAPE_RE: Final = re.compile(rb"\\(?:u([0-9a-fA-F]{4})|([\"\\/bfnrt]))")
_SIMPLE: Final = {b'"': b'"', b"\\": b"\\", b"/": b"/", b"b": b"\b", b"f": b"\f",
                  b"n": b"\n", b"r": b"\r", b"t": b"\t"}  # fmt: skip
_JSON_START: Final = (b"{", b"[")


def _has_key(value: object) -> bool:
    stack = [value]
    while stack:
        v = stack.pop()
        if isinstance(v, dict):
            for k, item in v.items():  # pyright: ignore[reportUnknownVariableType]
                if k in CREDENTIAL_KEYS:
                    return True
                stack.append(item)  # pyright: ignore[reportUnknownArgumentType]
        elif isinstance(v, list):
            stack.extend(v)  # pyright: ignore[reportUnknownArgumentType]
    return False


def _unescaped(data: bytes) -> bytes:
    r"""``data`` with its JSON string escapes of ASCII characters read: ``"\u0061ccessToken"``
    becomes ``"accessToken"``. Anything else is left as it is."""

    def one(m: re.Match[bytes]) -> bytes:
        if m.group(1) is not None:
            code = int(m.group(1), 16)
            return bytes([code]) if code < 0x80 else m.group(0)
        return _SIMPLE[m.group(2)]

    return _ESCAPE_RE.sub(one, data)


def looks_json(data: bytes) -> bool:
    return data.lstrip()[:1] in _JSON_START


def verdict(data: bytes, *, complete: bool, fail_closed: bool) -> str | None:
    """Why ``data`` may not be served, or None. ``CREDENTIALS``: it names a credential JSON
    key or holds a token, by pattern on the text as written and with its JSON escapes read, so
    a cut-off file and an escaped key both count, or it is JSON whose keys cannot be read
    (nested past parsing). ``fail_closed``: JSON not all in ``data`` (``complete`` False) could
    hold a key past what was read, so it is refused ``TOO_LARGE``. Never logged."""
    plain = _unescaped(data)
    if any(r.search(d) for r in (_TOKEN_RE, _KEY_RE) for d in (data, plain)):
        return CREDENTIALS
    if not looks_json(data):
        return None
    if not complete:
        return TOO_LARGE if fail_closed else None  # what it holds past the cut is not served
    try:
        parsed: object = json.loads(data)
    except RecursionError:
        return CREDENTIALS
    except ValueError:
        return None  # not JSON after all (a Markdown link, say): the patterns decided
    return CREDENTIALS if _has_key(parsed) else None
