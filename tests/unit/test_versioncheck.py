from __future__ import annotations

import json

import pytest

from rubban import versioncheck as vc


@pytest.mark.parametrize(
    ("tool", "output", "status"),
    [
        ("claude", "2.1.303 (Claude Code)", vc.Status.OK),
        ("claude", "2.1.304 (Claude Code)", vc.Status.OK),
        ("claude", "2.1.302 (Claude Code)", vc.Status.TOO_OLD),
        ("claude", "2.0.999 (Claude Code)", vc.Status.TOO_OLD),
        ("tmux", "tmux 3.7c", vc.Status.OK),
        ("tmux", "tmux 3.5a", vc.Status.TOO_OLD),
        ("tmux", "tmux next-3.8", vc.Status.OK),
        ("ttyd", "ttyd version 1.7.7-unknown", vc.Status.OK),
        ("ttyd", "ttyd version 1.6.3", vc.Status.TOO_OLD),
        ("claude", "garbage", vc.Status.UNPARSEABLE),
        ("claude", None, vc.Status.MISSING),
    ],
)
def test_evaluate(tool: str, output: str | None, status: vc.Status) -> None:
    assert vc.evaluate(tool, output).status is status


def test_ttyd_is_optional() -> None:
    assert vc.evaluate("ttyd", None).optional
    assert not vc.evaluate("claude", None).optional


def test_auth_status_reads_only_logged_in() -> None:
    # Account fields are placeholders; the parser must ignore them entirely.
    payload = {
        "loggedIn": True,
        "authMethod": "claude.ai",
        "email": "person@example.com",
        "orgName": "Example Org",
    }
    assert vc.parse_auth_status(json.dumps(payload)) is vc.SignIn.SIGNED_IN
    assert vc.parse_auth_status(json.dumps({"loggedIn": False})) is vc.SignIn.SIGNED_OUT


@pytest.mark.parametrize("out", ["", "not json", "[]", '{"loggedIn": "yes"}', "{}"])
def test_auth_status_unknown_when_unclear(out: str) -> None:
    assert vc.parse_auth_status(out) is vc.SignIn.UNKNOWN


@pytest.mark.parametrize("capability", sorted(vc.CAPABILITIES))
def test_each_capability_refuses_an_older_or_unknown_cli(capability: str) -> None:
    required = vc.CAPABILITIES[capability]
    older = (*required[:-1], required[-1] - 1)
    assert vc.supports(capability, required)
    assert vc.supports(capability, (*required[:-1], required[-1] + 1))
    assert not vc.supports(capability, older)
    assert not vc.supports(capability, None)


def test_meets_pads_a_shorter_version_with_zeros() -> None:
    """One compare for ``rub doctor`` and the board's footer (``/api/v1/about``)."""
    assert vc.meets((2, 1), (2, 1, 0))
    assert vc.meets((2, 1, 1), (2, 1, 0))
    assert not vc.meets((2, 0, 9), (2, 1, 0))
    assert not vc.meets((2,), (2, 1))


@pytest.mark.parametrize("capability", ["image_path_read", "typed_compact"])
def test_006_capabilities_were_measured_on_2_1_306(capability: str) -> None:
    """006 research R1 (an image named by path is read), R2 (a pasted /compact runs)."""
    assert not vc.supports(capability, (2, 1, 305))
    assert vc.supports(capability, (2, 1, 306))


def test_the_status_line_reading_was_measured_on_2_1_306() -> None:
    """008 research U1: the status-line input and ``--settings`` statusLine, on 2.1.306."""
    assert vc.CAPABILITIES["statusline_usage"] == (2, 1, 306)
    assert not vc.supports("statusline_usage", (2, 1, 305))
    assert not vc.supports("statusline_usage", None)
    assert vc.supports("statusline_usage", (2, 1, 306))
