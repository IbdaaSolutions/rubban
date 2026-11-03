"""Rubban — coordinate Claude Code sessions across a multi-repo workspace."""

from importlib import metadata

_UNKNOWN = "0+unknown"

try:  # the installed version (pyproject.toml, bumped by release-please): one source of truth
    __version__ = metadata.version("rubban")
except metadata.PackageNotFoundError:
    __version__ = _UNKNOWN  # a name, so release-please's version updater leaves this file alone
