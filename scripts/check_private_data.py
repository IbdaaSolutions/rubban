"""Private-data scan (Constitution X, gate R4).

Scans content for information that must never enter this public-ready repository:
absolute home paths, email addresses, non-documentation IP addresses (v4 and v6),
tailnet hostnames, Claude Code session links, and names from an untracked, per-user denylist.

Usage:
  python scripts/check_private_data.py                 # repo: working tree AND staged blobs
  python scripts/check_private_data.py PATH [PATH...]  # explicit files (used by tests, and by
                                                       # the commit-msg hook on the message file)
  python scripts/check_private_data.py --commits RANGE # commit messages, e.g. main..HEAD

The denylist lives at <config>/private-denylist.txt (one name per line, '#' comments)
and is never committed. A file with no names must say so explicitly with the line
``# rubban: no private names``; otherwise an empty list is treated as not configured.

Exit codes: 0 clean · 1 findings · 2 scanned nothing · 3 denylist not configured
(the private-name part did not run — that is not a pass).
"""

from __future__ import annotations

import ipaddress
import os
import re
import struct
import subprocess
import sys
import zlib
from collections.abc import Iterator
from pathlib import Path

# Home directories: /Users/<name> or /home/<name>, any Unicode username, with or without a
# trailing slash. Placeholders such as /Users/<you>, /home/{user}, /Users/$USER are not names.
HOME_PATH = re.compile(
    r"/(?:Users|home)/(?![<{$]|(?:you|me|user|name|username|runner|example)(?![\w.\-]))[\w.\-]+",
    re.UNICODE,
)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
# Candidate IPv6: hex groups with at least two colons; validated by ipaddress below.
IPV6 = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])")
TAILNET = re.compile(r"[A-Za-z0-9-]+\.[A-Za-z0-9-]+\.ts\.net\b")
# A Claude Code session's own link (Remote Control, or a "Claude-Session:" commit trailer): a
# captured session URL, runtime data that never enters the repo (Constitution X). Test fixtures
# use the placeholder ids "session_demo…" and "session_example…".
SESSION_URL = re.compile(r"claude\.ai/code/session_(?!demo|example)[A-Za-z0-9]{8,}")
# A dotted number is a version, not an address, only when a version token sits right before it:
# "version 1.2.3.4", "python3.14.0.1", "v1.2.3.4", a range pin (">=3.14.0.0"), or an exact pin
# glued to a package ("pkg==1.2.3.4"). A spaced "server == <ip>" is NOT a version.
VERSION_PREFIX = re.compile(
    r"(?:\bversion\s*[:=]?\s*|\bpython\s*|\bv|(?:>=|<=|~=|!=)\s*|[\w\]]==)$", re.IGNORECASE
)

ALLOWED_EMAILS = {"noreply@anthropic.com"}
ALLOWED_LOCAL_PARTS = {"git"}  # SSH remotes such as git@github.com:<owner>/<repo>.git
ALLOWED_EMAIL_DOMAINS = {"example.com", "example.org", "example.net"}
# "@file.md" in CLAUDE.md imports is not an address: a "domain" ending in a file extension.
FILE_EXTENSIONS = {
    "md",
    "py",
    "json",
    "txt",
    "toml",
    "ts",
    "tsx",
    "js",
    "sh",
    "yml",
    "yaml",
    "lock",
}
ALLOW_MARKER = "private-data: allow"
# This repository's own public URL: not a private name, whatever the local denylist holds. The
# changelog's generated links use it. Only this exact prefix; the bare name still counts.
OWN_PUBLIC_URL = "github.com/ibdaasolutions/rubban"  # private-data: allow
# Exactly that repository: a sibling such as .../rubban-other stays a finding.
_OWN_URL = re.compile(re.escape(OWN_PUBLIC_URL) + r"(?![\w-]|\.(?!git(?![\w-]))\w)")
# The copyright line names its holder, public by nature. NOTICE ships in the wheel as plain text,
# so it cannot carry an allow marker. Only this phrase; the name anywhere else still counts.
_OWN_COPYRIGHT = re.compile(r"copyright (?:\d{4} )?ibdaa solutions")  # private-data: allow
EMPTY_DENYLIST_MARKER = "# rubban: no private names"
DOC_NETS = [
    ipaddress.ip_network(n)
    for n in (
        "192.0.2.0/24",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "127.0.0.0/8",
        "0.0.0.0/32",
        "2001:db8::/32",
        "::1/128",
        "::/128",
    )
]
CGNAT = ipaddress.ip_network("100.64.0.0/10")  # private-data: allow
SKIP_PARTS = {"node_modules", ".venv", ".git"}

EXIT_FINDINGS = 1
EXIT_SCANNED_NOTHING = 2
EXIT_DENYLIST_MISSING = 3


def _config_dir() -> Path:
    env = os.environ.get("RUBBAN_CONFIG_DIR")
    if env:
        return Path(env)
    from platformdirs import user_config_dir

    return Path(user_config_dir("rubban"))


def load_denylist() -> list[str] | None:
    """Names to flag, or None when the denylist is not (validly) configured."""
    path = _config_dir() / "private-denylist.txt"
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    names = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not names and EMPTY_DENYLIST_MARKER not in text:
        return None
    return names


def _ip_is_private_data(text: str) -> bool:
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return False
    if any(ip.version == net.version and ip in net for net in DOC_NETS):
        return False
    return ip.is_private or ip.is_global or (ip.version == 4 and ip in CGNAT)


def _looks_like_version(line: str, start: int) -> bool:
    return VERSION_PREFIX.search(line[:start]) is not None


def scan_text(text: str, denylist: list[str]) -> list[str]:
    findings: list[str] = []
    for n, line in enumerate(text.splitlines(), 1):
        if ALLOW_MARKER in line:
            continue
        findings.extend(f"{n}: home path {m.group(0)!r}" for m in HOME_PATH.finditer(line))
        for m in EMAIL.finditer(line):
            addr = m.group(0)
            local, domain = addr.lower().split("@", 1)
            if (
                addr.lower() not in ALLOWED_EMAILS
                and domain not in ALLOWED_EMAIL_DOMAINS
                and local not in ALLOWED_LOCAL_PARTS
                and domain.rsplit(".", 1)[-1] not in FILE_EXTENSIONS
            ):
                findings.append(f"{n}: email address")
        for m in IPV4.finditer(line):
            if _ip_is_private_data(m.group(0)) and not _looks_like_version(line, m.start()):
                findings.append(f"{n}: IP address {m.group(0)}")
        for m in IPV6.finditer(line):
            if m.group(0).count(":") >= 2 and _ip_is_private_data(m.group(0)):
                findings.append(f"{n}: IPv6 address {m.group(0)}")
        findings.extend(
            f"{n}: tailnet hostname"
            for m in TAILNET.finditer(line)
            if not m.group(0).startswith("example.")
        )
        findings.extend(f"{n}: Claude Code session link" for _ in SESSION_URL.finditer(line))
        low = _OWN_COPYRIGHT.sub("", _OWN_URL.sub("", line.lower()))
        findings.extend(f"{n}: denylisted private name" for name in denylist if name.lower() in low)
    return findings


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_PIXELS = {b"IDAT", b"fdAT"}  # compressed pixels (and APNG frames): bytes, never text


# Inflated text per FILE, all compressed chunks together (a running total, not per chunk): many
# large zTXt/iTXt chunks cannot make the scan use unbounded memory. Past it the file is scanned
# whole as bytes. The environment variable exists so the gate's proof can use a small cap.
INFLATE_CAP = int(os.environ.get("RUBBAN_SCAN_INFLATE_CAP", str(64 << 20)))


class _OverCap(Exception):
    pass


def _inflate(data: bytes, budget: list[int]) -> bytes:
    """Inflate ``data``, charging ``budget[0]``; raises _OverCap once the file's total passes it.
    Data that is not zlib is returned as it is (scanned raw)."""
    try:
        out = zlib.decompressobj().decompress(data, budget[0] + 1)
    except zlib.error:
        return data
    if len(out) > budget[0]:
        raise _OverCap
    budget[0] -= len(out)
    return out


def _png_text(raw: bytes) -> bytes | None:
    """Everything in a PNG except its compressed pixels: text chunks (compressed ones inflated),
    metadata such as eXIf, and anything after IEND. None when it is not a well-formed PNG, so the
    caller scans the whole file instead (never less than before); also None once the file's
    inflated text passes INFLATE_CAP."""
    if not raw.startswith(PNG_SIGNATURE):
        return None
    try:
        return _png_chunks(raw, [INFLATE_CAP])
    except _OverCap:
        return None


def _png_chunks(raw: bytes, budget: list[int]) -> bytes | None:
    out: list[bytes] = []
    at = len(PNG_SIGNATURE)
    while at + 8 <= len(raw):
        (size,) = struct.unpack(">I", raw[at : at + 4])
        kind, data = raw[at + 4 : at + 8], raw[at + 8 : at + 8 + size]
        if len(data) != size or not kind.isalpha():
            return None
        at += 12 + size
        if kind == b"zTXt":  # keyword, NUL, method, compressed text
            key, _, rest = data.partition(b"\x00")
            out += [key, _inflate(rest[1:], budget)]
        elif kind == b"iTXt":  # keyword, NUL, flag, method, language, NUL, keyword, NUL, text
            key, _, rest = data.partition(b"\x00")
            flag, body = rest[:1], rest[2:]
            lang, _, body = body.partition(b"\x00")
            tkey, _, text = body.partition(b"\x00")
            out += [key, lang, tkey, _inflate(text, budget) if flag == b"\x01" else text]
        elif kind not in PNG_PIXELS:
            out.append(data)
        if kind == b"IEND":
            out.append(raw[at:])  # appended after the image: scanned
            return b"\n".join(out)
    return None


def _text_of(rel: str, raw: bytes) -> str:
    # Every file is scanned, binaries included (decoded leniently): a compiled file or an image
    # can embed paths. Only a PNG's compressed pixels are left out: they are not text.
    if rel.lower().endswith(".png") and (text := _png_text(raw)) is not None:
        raw = text
    return raw.decode("utf-8", errors="replace")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout


def _skip(rel: str) -> bool:
    p = Path(rel)
    return bool(SKIP_PARTS & set(p.parts))


def repo_sources(repo: Path) -> Iterator[tuple[str, str]]:
    """Yield (label, text) for the working tree and for every staged blob.

    Staged blobs are read from the index (``git show :path``), so private data that is
    staged but already removed from the working tree is still caught.
    """
    for rel in _git(repo, "ls-files", "--cached", "--others", "--exclude-standard").splitlines():
        f = repo / rel
        if not rel or _skip(rel) or not f.is_file():
            continue
        yield rel, _text_of(rel, f.read_bytes())
    staged = _git(repo, "diff", "--cached", "--name-only", "--diff-filter=ACMR").splitlines()
    for rel in staged:
        if not rel or _skip(rel):
            continue
        blob = subprocess.run(["git", "show", f":{rel}"], cwd=repo, capture_output=True)
        if blob.returncode != 0:
            continue
        yield f"{rel} (staged)", _text_of(rel, blob.stdout)


def file_sources(paths: list[Path]) -> Iterator[tuple[str, str]]:
    for f in paths:
        if _skip(str(f)) or not f.is_file():
            continue
        yield str(f), _text_of(str(f), f.read_bytes())


def commit_sources(repo: Path, revs: str) -> Iterator[tuple[str, str]]:
    """Yield (label, message) for every commit in ``revs`` (a range such as ``main..HEAD``)."""
    for rev in _git(repo, "rev-list", revs).split():
        yield f"commit {rev[:12]}", _git(repo, "log", "-1", "--format=%B", rev)


def main(argv: list[str]) -> int:
    repo = Path(__file__).resolve().parent.parent
    if argv[1:2] == ["--commits"]:
        if len(argv) != 3:
            print("usage: check_private_data.py --commits RANGE")
            return EXIT_SCANNED_NOTHING
        sources = commit_sources(repo, argv[2])
    elif len(argv) > 1:
        sources = file_sources([Path(a) for a in argv[1:]])
    else:
        sources = repo_sources(repo)
    denylist = load_denylist()
    total = 0
    scanned = 0
    for label, text in sources:
        scanned += 1
        for finding in scan_text(text, denylist or []):
            total += 1
            print(f"{label}:{finding}")
    if scanned == 0:
        print("NOT RUN: scanned nothing")
        return EXIT_SCANNED_NOTHING
    if total:
        print(f"FAIL: {total} private-data finding(s) in {scanned} source(s)")
        return EXIT_FINDINGS
    if denylist is None:
        print(
            "NOT RUN (partial): no private data found by pattern, but the private-name denylist"
            f" is not configured at {_config_dir() / 'private-denylist.txt'}"
        )
        return EXIT_DENYLIST_MISSING
    print(f"OK: no private data found in {scanned} source(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
