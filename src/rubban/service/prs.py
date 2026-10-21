"""PRs & CI through the owner's own ``gh`` (007 research W4, W9.5, W9.13).

``gh`` is found once, when the service starts, and run with one of two fixed argv lists only
(``ALLOWED``), both read-only, in the member's folder, with no shell, stdin closed, a timeout
and an environment of a few allow-listed names: no token, host or repo of the service's own
environment ever reaches it, so ``gh`` uses the owner's own sign-in for the repository's own
remote. What ``gh`` writes on stderr only decides the outcome: it is never returned or logged.
Results are kept a minute per member, so an open pane never makes ``gh`` run more than that.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

PR_FIELDS: Final = "number,title,url,headRefName,updatedAt,reviewDecision,statusCheckRollup"
PR_LIST: Final = ("pr", "list", "--state", "open", "--json", PR_FIELDS, "--limit", "20")
REPO_VIEW: Final = ("repo", "view", "--json", "url")
ALLOWED: Final = (PR_LIST, REPO_VIEW)  # every argv gh is ever given (W9.5)
TIMEOUT: Final = 10.0
CACHE_SECONDS: Final = 60.0
OUTPUT_MAX: Final = 4 * 1024 * 1024  # more than 20 PRs ever need: anything past it is refused
ENV_KEEP: Final = ("HOME", "PATH", "USER", "LANG", "LC_ALL", "TMPDIR", "XDG_CONFIG_HOME",
                   "GH_CONFIG_DIR")  # fmt: skip
ENV_SET: Final = {"GH_PROMPT_DISABLED": "1", "NO_COLOR": "1", "GH_NO_UPDATE_NOTIFIER": "1"}
TEXT_MAX: Final = 300  # a title, branch or check name as shown
FAILING_MAX: Final = 20

# The error outcomes the board shows (contracts/service-api.md).
GH_MISSING: Final = "gh_missing"
GH_SIGNED_OUT: Final = "gh_signed_out"
NO_GITHUB_REMOTE: Final = "no_github_remote"
GH_TIMEOUT: Final = "gh_timeout"
GH_FAILED: Final = "gh_failed"  # gh answered, but not with what these argv lists give
MISSING_PATH: Final = "missing_path"  # the member's folder is not there

REVIEWS: Final = {"APPROVED": "approved", "CHANGES_REQUESTED": "changes_requested",
                  "REVIEW_REQUIRED": "review_required"}  # fmt: skip
# CheckRun (status, conclusion) and StatusContext (state), from gh's docs (INFERRED, W4).
_RUN_PENDING: Final = frozenset({"QUEUED", "IN_PROGRESS", "WAITING", "PENDING", "REQUESTED"})
# gh's own exit status for "authentication required" (MEASURED 2026-10-21 on gh 2.102.0 with an
# empty config folder: 4, "To get started with GitHub CLI, please run:  gh auth login").
GH_EXIT_AUTH: Final = 4
# What gh says when its sign-in is missing or refused (lowercased, spaces collapsed): its own
# phrases, never a bare "auth", "login" or "authentication", which other text holds
# ("author-tools", "proxy authentication"). MEASURED with a bad token: "HTTP 401: Bad
# credentials (…)" then "Try authenticating with:  gh auth login -h github.com", exit 1.
SIGNED_OUT_PHRASES: Final = ("gh auth login", "not logged in", "not logged into any github hosts",
                             "http 401", "authentication required")  # fmt: skip
_PASSING: Final = frozenset({"SUCCESS", "NEUTRAL", "SKIPPED"})
_FAILING: Final = frozenset({"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED",
                             "STARTUP_FAILURE", "STALE", "ERROR"})  # fmt: skip
_CONTEXT_PENDING: Final = frozenset({"PENDING", "EXPECTED"})


def find_gh() -> str | None:
    """Where ``gh`` is, looked up once when the service starts."""
    return shutil.which("gh")


def gh_env(environ: Mapping[str, str]) -> dict[str, str]:
    """The only environment ``gh`` gets: the allow-listed names that are set, and no prompts,
    colours or update checks."""
    return {k: environ[k] for k in ENV_KEEP if k in environ} | ENV_SET


class GhError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def run(gh: str, argv: tuple[str, ...], cwd: Path) -> str:
    """``gh`` with one of the ``ALLOWED`` argv lists in ``cwd``: its output, or GhError with the
    outcome. ValueError for any other argv, before anything runs. The only process this module
    starts (tests/safety/test_no_forbidden_calls.py)."""
    if argv not in ALLOWED:
        raise ValueError("argv not allowed")
    try:
        done = subprocess.run(  # noqa: S603 — fixed argv from ALLOWED, no shell
            [gh, *argv], cwd=cwd, env=gh_env(os.environ), stdin=subprocess.DEVNULL,
            capture_output=True, timeout=TIMEOUT, check=False, shell=False,
        )  # fmt: skip
    except subprocess.TimeoutExpired as exc:
        raise GhError(GH_TIMEOUT) from exc
    except OSError as exc:  # removed or no longer runnable since the service started
        raise GhError(GH_MISSING) from exc
    if done.returncode != 0:
        raise GhError(outcome(done.returncode, done.stderr, argv))
    if len(done.stdout) > OUTPUT_MAX:
        raise GhError(GH_FAILED)
    return done.stdout.decode("utf-8", "replace")


def outcome(returncode: int, stderr: bytes, argv: tuple[str, ...]) -> str:
    """The error code a failed ``gh`` run gives the board: one of this module's codes, never
    any of what gh wrote (that only decides which)."""
    said = " ".join(stderr[:OUTPUT_MAX].decode("utf-8", "replace").lower().split())
    if returncode == GH_EXIT_AUTH or any(p in said for p in SIGNED_OUT_PHRASES):
        return GH_SIGNED_OUT
    return NO_GITHUB_REMOTE if argv == REPO_VIEW else GH_FAILED


# --- parsing, defensively: anything unexpected is dropped or "unknown" ------------------------


def _text(v: object) -> str | None:
    return v[:TEXT_MAX] if isinstance(v, str) and v else None


def _github_url(v: object) -> str | None:
    """A link the board may open: https only, never another scheme."""
    return v if isinstance(v, str) and v.startswith("https://") and len(v) < 2048 else None


def check_state(item: object) -> str:
    """One rollup entry: a CheckRun (status, conclusion) or a StatusContext (state)."""
    if not isinstance(item, dict):
        return "unknown"
    d = cast(dict[str, object], item)
    if "state" in d and "status" not in d:
        state = d.get("state")
        if state in _PASSING:
            return "passing"
        if state in _FAILING:
            return "failing"
        return "pending" if state in _CONTEXT_PENDING else "unknown"
    status, conclusion = d.get("status"), d.get("conclusion")
    if status in _RUN_PENDING:
        return "pending"
    if status != "COMPLETED":
        return "unknown"
    if conclusion in _PASSING:
        return "passing"
    return "failing" if conclusion in _FAILING else "unknown"


def checks(rollup: object) -> dict[str, object]:
    """``{state: passing|failing|pending|none|unknown, failing: [names]}``. A failing check
    decides it, then one that cannot be read, then one still running."""
    if not isinstance(rollup, list):
        return {"state": "unknown", "failing": []}
    items = cast(list[object], rollup)
    if not items:
        return {"state": "none", "failing": []}
    states = [check_state(i) for i in items]
    failing: list[str] = []
    for item, state in zip(items, states, strict=True):
        if state == "failing" and isinstance(item, dict):
            d = cast(dict[str, object], item)
            name = _text(d.get("name")) or _text(d.get("context"))
            if name is not None and name not in failing and len(failing) < FAILING_MAX:
                failing.append(name)
    for state in ("failing", "unknown", "pending"):
        if state in states:
            return {"state": state, "failing": failing}
    return {"state": "passing", "failing": []}


def parse_prs(stdout: str) -> list[dict[str, object]]:
    """``gh pr list --json …`` as the board's PRs. GhError(gh_failed) if it is not a list."""
    try:
        rows: object = json.loads(stdout)
    except ValueError as exc:
        raise GhError(GH_FAILED) from exc
    if not isinstance(rows, list):
        raise GhError(GH_FAILED)
    out: list[dict[str, object]] = []
    for row in cast(list[object], rows)[:20]:
        if not isinstance(row, dict):
            continue
        d = cast(dict[str, object], row)
        number = d.get("number")
        if not isinstance(number, int) or isinstance(number, bool):
            continue
        review = d.get("reviewDecision")
        out.append({
            "number": number, "title": _text(d.get("title")) or "",
            "url": _github_url(d.get("url")), "branch": _text(d.get("headRefName")),
            "updated_at": _text(d.get("updatedAt")),
            "review": REVIEWS.get(review) if isinstance(review, str) else None,
            "checks": checks(d.get("statusCheckRollup")),
        })  # fmt: skip
    return out


def repo_url(stdout: str) -> str | None:
    try:
        data: object = json.loads(stdout)
    except ValueError:
        return None
    return _github_url(cast(dict[str, object], data).get("url")) if isinstance(data, dict) else None


def at() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def fetch(gh: str | None, folder: Path) -> dict[str, object]:
    """One member's open PRs, or ``{error}``; blocking (the route runs it off the event loop)."""
    if gh is None:
        return {"error": GH_MISSING, "at": at()}
    if not folder.is_dir():
        return {"error": MISSING_PATH, "at": at()}
    try:
        url = repo_url(run(gh, REPO_VIEW, folder))
        prs = parse_prs(run(gh, PR_LIST, folder))
    except GhError as exc:
        return {"error": exc.code, "at": at()}
    return {"prs": prs, "repo": url, "at": at()}


@dataclass
class Prs:
    """The service's ``gh`` (found once at start) and its per-member minute of results."""

    gh: str | None
    clock: Callable[[], float] = time.monotonic
    _cache: dict[tuple[str, str], tuple[float, dict[str, object]]] = field(
        default_factory=dict[tuple[str, str], tuple[float, dict[str, object]]]
    )

    def cached(self, key: tuple[str, str]) -> dict[str, object] | None:
        hit = self._cache.get(key)
        if hit is not None and self.clock() - hit[0] < CACHE_SECONDS:
            return hit[1]
        return None

    def keep(self, key: tuple[str, str], result: dict[str, object]) -> None:
        now = self.clock()
        self._cache = {k: v for k, v in self._cache.items() if now - v[0] < CACHE_SECONDS}
        self._cache[key] = (now, result)
