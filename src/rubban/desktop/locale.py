"""The desktop app's language: the first of the computer's preferred languages that has a
catalogue, else the source locale (015 research D12). No language code is named here."""

from __future__ import annotations

import os
import re
import subprocess

from rubban import hostos, messages


def preferred() -> list[str]:
    """The computer's preferred languages, most preferred first, as BCP 47-ish tags."""
    tags: list[str] = []
    if hostos.MACOS:
        try:
            out = subprocess.run(
                ["/usr/bin/defaults", "read", "-g", "AppleLanguages"],
                capture_output=True, text=True, timeout=5, check=False,
            ).stdout  # fmt: skip
            tags += re.findall(r'"?([A-Za-z]{2,3}(?:-[A-Za-z0-9]+)*)"?\s*,?\s*$', out, re.M)
        except OSError, subprocess.SubprocessError:
            pass
    for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        for part in os.environ.get(name, "").split(":"):
            tag = part.split(".")[0].replace("_", "-")
            if tag and tag not in ("C", "POSIX"):
                tags.append(tag)
    return tags


def choose(tags: list[str], available: list[str]) -> str:
    for tag in tags:
        for candidate in (tag, tag.split("-")[0]):
            if candidate in available:
                return candidate
    return messages.SOURCE_LOCALE


def current() -> str:
    return choose(preferred(), messages.active_locales())
