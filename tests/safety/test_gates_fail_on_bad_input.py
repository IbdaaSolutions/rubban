"""Every repo-wide gate must be shown to fail on known-bad input before its pass is trusted.

Constitution, Development Workflow: "A verification step that cannot fail is worse than
none, because it is trusted." Known-bad inputs are generated at test time so the repo
itself never contains them.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / "scripts"


def _run(
    *args: str, cwd: Path | None = None, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, env=env)


def _require_gitleaks() -> None:
    # A missing tool means the proof did not run; that must fail, not skip (a skipped proof
    # silently downgrades a PROVEN gate).
    if shutil.which("gitleaks") is None:
        pytest.fail("gitleaks is required for gate R1 proofs (brew install gitleaks)")


def _require_board() -> None:
    if not (REPO / "board" / "node_modules").is_dir():
        pytest.fail("board dependencies are required for gate proofs (cd board && npm install)")


# --- R2: locale key parity -------------------------------------------------------------


def _catalogue(tmp: Path, en: dict[str, object], ar: dict[str, object]) -> Path:
    root = tmp / "i18n"
    for loc, data in (("en", en), ("ar", ar)):
        (root / loc).mkdir(parents=True)
        (root / loc / "board.json").write_text(json.dumps(data), encoding="utf-8")
        meta = {"dir": "rtl" if loc == "ar" else "ltr"}
        (root / loc / "_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return root


def test_parity_fails_on_missing_key(tmp_path: Path) -> None:
    root = _catalogue(tmp_path, {"lanes": {"working": "Working"}}, {"lanes": {}})
    r = _run(sys.executable, str(SCRIPTS / "check_i18n_parity.py"), str(root))
    assert r.returncode == 1
    assert "ar/board.json: missing key lanes.working" in r.stdout


def test_parity_fails_on_missing_namespace_in_third_locale(tmp_path: Path) -> None:
    root = _catalogue(tmp_path, {"a": "x"}, {"a": "y"})
    (root / "xx").mkdir()  # a new locale with no files at all
    r = _run(sys.executable, str(SCRIPTS / "check_i18n_parity.py"), str(root))
    assert r.returncode == 1
    assert "xx: missing namespace file board.json" in r.stdout


def test_parity_ignores_underscore_metadata(tmp_path: Path) -> None:
    root = _catalogue(tmp_path, {"a": "x"}, {"a": "y"})
    (root / "ar" / "_review.json").write_text('{"unconfirmed": ["a"]}', encoding="utf-8")
    r = _run(sys.executable, str(SCRIPTS / "check_i18n_parity.py"), str(root))
    assert r.returncode == 0, r.stdout


def test_parity_fails_on_missing_plural_form(tmp_path: Path) -> None:
    root = _catalogue(
        tmp_path,
        {"n_one": "{{count}} item", "n_other": "{{count}} items"},
        {"n_one": "a", "n_two": "b", "n_other": "c"},  # Arabic also needs zero, few, many
    )
    for loc, forms in (
        ("en", ["one", "other"]),
        ("ar", ["zero", "one", "two", "few", "many", "other"]),
    ):
        meta = {"dir": "rtl" if loc == "ar" else "ltr", "plurals": forms}
        (root / loc / "_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    r = _run(sys.executable, str(SCRIPTS / "check_i18n_parity.py"), str(root))
    assert r.returncode == 1
    assert "ar/board.json: plural key n forms differ (missing ['few', 'many', 'zero']" in r.stdout


def test_parity_fails_on_misspelt_placeholder(tmp_path: Path) -> None:
    root = _catalogue(tmp_path, {"c": "{{lane}}: {{count}}"}, {"c": "{{lne}}: {{count}}"})
    r = _run(sys.executable, str(SCRIPTS / "check_i18n_parity.py"), str(root))
    assert r.returncode == 1 and "placeholders differ for c" in r.stdout


def test_parity_passes_on_real_catalogue() -> None:
    r = _run(sys.executable, str(SCRIPTS / "check_i18n_parity.py"), str(REPO / "i18n"))
    assert r.returncode == 0, r.stdout


# --- R4: private data --------------------------------------------------------------------


def test_private_data_fails_on_home_path_email_ip(tmp_path: Path) -> None:
    bad = tmp_path / "bad.md"
    user = "some" + "one"
    ip = ".".join(["10", "1", "2", "3"])
    bad.write_text(
        f"path /Users/{user}/code\nmail {user}@corp-mail.test\nhost {ip}\n",
        encoding="utf-8",
    )
    r = _run(sys.executable, str(SCRIPTS / "check_private_data.py"), str(bad))
    assert r.returncode == 1, r.stdout
    assert "home path" in r.stdout
    assert "email address" in r.stdout
    assert "IP address" in r.stdout


def test_private_data_fails_on_denylisted_name(tmp_path: Path) -> None:
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "private-denylist.txt").write_text("# private names\nsecretproject\n", encoding="utf-8")
    bad = tmp_path / "bad.md"
    bad.write_text("Notes about SecretProject launch\n", encoding="utf-8")
    env = {"RUBBAN_CONFIG_DIR": str(cfg), "PATH": "/usr/bin:/bin"}
    r = _run(sys.executable, str(SCRIPTS / "check_private_data.py"), str(bad), env=env)
    assert r.returncode == 1, r.stdout
    assert "denylisted private name" in r.stdout


def test_private_data_reports_not_run_on_empty_input(tmp_path: Path) -> None:
    r = _run(sys.executable, str(SCRIPTS / "check_private_data.py"), str(tmp_path / "missing.md"))
    assert r.returncode == 2
    assert "NOT RUN" in r.stdout


# --- R1: secret scan -------------------------------------------------------------------


def test_gitleaks_fails_on_fake_key(tmp_path: Path) -> None:
    _require_gitleaks()
    # Assembled at runtime so no secret-shaped string is committed.
    key_id = "AKIA" + "QYLPMN5HHHFPZAM2"
    secret = "".join(["1tUm636uS1yOEcfP", "5pvfqJ/ml36mF7Ak", "yHsEU0IU"])  # gitleaks:allow
    (tmp_path / "creds.env").write_text(
        f"aws_access_key_id={key_id}\naws_secret_access_key={secret}\n", encoding="utf-8"
    )
    r = _run(
        "gitleaks",
        "dir",
        str(tmp_path),
        "--no-banner",
        "--redact",
        "--config",
        str(REPO / ".gitleaks.toml"),
    )
    assert r.returncode == 1, r.stdout + r.stderr


# --- R3: no UI literals on the board -----------------------------------------------------


def test_board_literal_rule_fails_on_fixture() -> None:
    _require_board()
    r = _run("npx", "eslint", "--no-ignore", "tests/lint-fixtures/literal.tsx", cwd=REPO / "board")
    assert r.returncode == 1, r.stdout + r.stderr
    assert "rubban/no-ui-literals" in r.stdout


# --- P1/P3: Python lint and types ---------------------------------------------------------


def test_ruff_fails_on_bad_python(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text("import os\n", encoding="utf-8")  # unused import (F401)
    r = _run(sys.executable, "-m", "ruff", "check", "--no-cache", str(bad), cwd=REPO)
    assert r.returncode == 1, r.stdout


def test_pyright_fails_on_type_error(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text("x: int = 'not an int'\n", encoding="utf-8")
    r = _run(sys.executable, "-m", "pyright", str(bad), cwd=REPO)
    assert r.returncode == 1, r.stdout


# --- B1: board types ------------------------------------------------------------------------


def test_tsc_b_fails_on_type_error() -> None:
    _require_board()
    bad = REPO / "board" / "src" / "__gate_probe__.ts"
    bad.write_text("export const x: number = 'nope';\n", encoding="utf-8")
    try:
        r = _run("npx", "tsc", "-b", "--force", cwd=REPO / "board")
        assert r.returncode != 0, r.stdout
    finally:
        bad.unlink()


# --- P2/P4/B3: formatter, Python tests, board unit tests ----------------------------------


def test_ruff_format_fails_on_unformatted(tmp_path: Path) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text("x=( 1,2 )\n", encoding="utf-8")
    r = _run(sys.executable, "-m", "ruff", "format", "--check", "--no-cache", str(bad), cwd=REPO)
    assert r.returncode == 1, r.stdout


def test_pytest_fails_on_failing_test(tmp_path: Path) -> None:
    bad = tmp_path / "test_probe.py"
    bad.write_text("def test_probe():\n    assert 1 == 2\n", encoding="utf-8")
    r = _run(
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "--rootdir",
        str(tmp_path),
        str(bad),
        cwd=REPO,
    )
    assert r.returncode == 1, r.stdout


def test_vitest_fails_on_failing_test() -> None:
    _require_board()
    probe = REPO / "board" / "tests" / "unit" / "__gate_probe__.test.ts"
    probe.write_text("it('probe', () => { expect(1).toBe(2); });\n", encoding="utf-8")
    try:
        r = _run("npx", "vitest", "run", "tests/unit/__gate_probe__.test.ts", cwd=REPO / "board")
        assert r.returncode == 1, r.stdout
    finally:
        probe.unlink()


# --- Regressions from Phase 1 reviews (scanner false passes) -----------------------------------


def _scan(tmp_path: Path, text: str, *, binary: bool = False) -> subprocess.CompletedProcess[str]:
    f = tmp_path / ("bad.bin" if binary else "bad.txt")
    if binary:
        f.write_bytes(b"\x00\xff" + text.encode() + b"\x00")
    else:
        f.write_text(text, encoding="utf-8")
    return _run(sys.executable, str(SCRIPTS / "check_private_data.py"), str(f))


@pytest.mark.parametrize(
    "line",
    [
        'server = "' + ".".join(["192", "168", "1", "10"]) + '"',
        "ssh dev@" + ".".join(["100", "101", "102", "103"]),
        "device: " + ".".join(["10", "1", "2", "3"]),
        "server == " + ".".join(["10", "1", "2", "3"]),
        "home /home/" + "user-private/secret",
        "home /Users/" + "alice",
        "home /Users/" + "José/code",
        "addr " + ":".join(["fd12", "3456", "789a", "", "1"]),
    ],
)
def test_private_data_catches_previous_false_negatives(tmp_path: Path, line: str) -> None:
    r = _scan(tmp_path, line + "\n")
    assert r.returncode == 1, r.stdout


@pytest.mark.parametrize(
    "line",
    ["pkg==1.2.3.4", "version: 2.1.303.0", "v1.2.3.4", "python3.14.0.1", "requires >=3.14.0.0"],
)
def test_private_data_allows_versions(tmp_path: Path, line: str) -> None:
    r = _scan(tmp_path, line + "\n")
    assert r.returncode != 1, r.stdout


def test_private_data_scans_binary_files(tmp_path: Path) -> None:
    r = _scan(tmp_path, "/Users/" + "someone/project/x.py", binary=True)
    assert r.returncode == 1, r.stdout


def test_private_data_denylist_states(tmp_path: Path) -> None:
    clean = tmp_path / "clean.md"
    clean.write_text("nothing private here\n", encoding="utf-8")
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    env = {"RUBBAN_CONFIG_DIR": str(cfg), "PATH": "/usr/bin:/bin"}
    script = str(SCRIPTS / "check_private_data.py")
    assert _run(sys.executable, script, str(clean), env=env).returncode == 3  # missing
    (cfg / "private-denylist.txt").write_text("# nothing\n", encoding="utf-8")
    assert _run(sys.executable, script, str(clean), env=env).returncode == 3  # empty, no marker
    (cfg / "private-denylist.txt").write_text("# rubban: no private names\n", encoding="utf-8")
    assert _run(sys.executable, script, str(clean), env=env).returncode == 0


def test_private_data_scans_staged_blob_not_just_worktree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPTS / "check_private_data.py", repo / "scripts")
    git = ("git", "-c", "user.name=t", "-c", "user.email=t@example.com")
    _run("git", "init", "-q", cwd=repo)
    leak = repo / "notes.md"
    leak.write_text("path /Users/" + "someone/secret\n", encoding="utf-8")
    _run(*git, "add", "notes.md", cwd=repo)
    leak.write_text("redacted in the working tree only\n", encoding="utf-8")  # not re-staged
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "private-denylist.txt").write_text("# rubban: no private names\n", encoding="utf-8")
    env = {"RUBBAN_CONFIG_DIR": str(cfg), "PATH": "/usr/bin:/bin:/opt/homebrew/bin"}
    r = _run(sys.executable, str(repo / "scripts" / "check_private_data.py"), cwd=repo, env=env)
    assert r.returncode == 1, r.stdout
    assert "(staged)" in r.stdout


@pytest.mark.parametrize("value", [None, [], {}, "", "   ", 3])
def test_parity_rejects_unusable_values(tmp_path: Path, value: object) -> None:
    root = _catalogue(tmp_path, {"save": "Save"}, {"save": value})
    r = _run(sys.executable, str(SCRIPTS / "check_i18n_parity.py"), str(root))
    assert r.returncode == 1, r.stdout


def test_private_data_scans_images(tmp_path: Path) -> None:
    img = tmp_path / "shot.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + ("/Users/" + "someone/x").encode())
    r = _run(sys.executable, str(SCRIPTS / "check_private_data.py"), str(img))
    assert r.returncode == 1, r.stdout


def test_parity_fails_on_locale_without_catalogue(tmp_path: Path) -> None:
    root = _catalogue(tmp_path, {"a": "x"}, {"a": "y"})
    (root / "xx").mkdir()
    (root / "xx" / "_meta.json").write_text('{"dir": "ltr"}', encoding="utf-8")
    r = _run(sys.executable, str(SCRIPTS / "check_i18n_parity.py"), str(root))
    assert r.returncode == 1
    assert "xx: no catalogue files" in r.stdout


def test_parity_fails_without_direction_metadata(tmp_path: Path) -> None:
    root = _catalogue(tmp_path, {"a": "x"}, {"a": "y"})
    (root / "ar" / "_meta.json").unlink()
    r = _run(sys.executable, str(SCRIPTS / "check_i18n_parity.py"), str(root))
    assert r.returncode == 1
    assert "ar: _meta.json missing" in r.stdout


def test_private_data_import_syntax_is_not_an_email(tmp_path: Path) -> None:
    r = _scan(tmp_path, "rules\\n@extra.md and @docs/notes.md\n")
    assert r.returncode != 1, r.stdout
    r = _scan(tmp_path, "contact " + "someone" + "@" + "corp-mail.io\n")
    assert r.returncode == 1, r.stdout


# --- P5: scale and timing (SC-004), the `perf` marker ----------------------------------------

_SLOW_PROBE = (
    "import time\nimport pytest\n\npytestmark = pytest.mark.perf\n\n\n"
    "def test_probe_answers_in_time():\n    start = time.monotonic()\n    time.sleep(0.2)\n"
    "    assert time.monotonic() - start < 0.05\n"
)


def _perf(*args: str) -> subprocess.CompletedProcess[str]:
    """pytest with the repo's own configuration (its markers and the default deselection)."""
    return _run(sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-c",
                str(REPO / "pyproject.toml"), "--rootdir", str(REPO), *args, cwd=REPO)  # fmt: skip


def test_perf_check_fails_on_a_slow_probe(tmp_path: Path) -> None:
    """P5's command (`-m perf`) runs perf-marked tests and fails when one is over its budget."""
    probe = tmp_path / "test_slow_probe.py"
    probe.write_text(_SLOW_PROBE, encoding="utf-8")
    r = _perf("-m", "perf", str(probe))
    assert r.returncode == 1 and "1 failed" in r.stdout, r.stdout
    # Without `-m perf` the default options deselect it: P4 alone would never run P5's tests.
    r = _perf(str(probe))
    assert r.returncode == 5 and "1 deselected" in r.stdout, r.stdout


def test_perf_check_selects_the_scale_tests() -> None:
    """P5 never scans nothing: its command collects the scale tests."""
    r = _perf("-m", "perf", "--collect-only", str(REPO / "tests" / "integration" / "test_scale.py"))
    assert r.returncode == 0 and "test_scale.py::" in r.stdout, r.stdout
