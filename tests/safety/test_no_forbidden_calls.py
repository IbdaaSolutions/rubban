"""Static guards for Constitution I, II and IV over everything under src/rubban.

I   — no Anthropic API / Agent SDK, no credential files or keychain access.
II  — no git write operations anywhere in Rubban's code.
IV  — no permission-bypass flags or modes in Rubban's code.

Each scanner is proven against known-bad fixtures in this file before it judges src/.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from tests.safety._ast_scan import runtime_getattr

SRC = Path(__file__).resolve().parents[2] / "src" / "rubban"

FORBIDDEN_IMPORTS = re.compile(r"^(anthropic|claude_agent_sdk|claude_code_sdk)(\.|$)")
FORBIDDEN_TEXT = [
    re.compile(r"api\.anthropic\.com"),
    re.compile(r"\.credentials\.json"),
    re.compile(r"Claude Code-credentials"),  # macOS keychain service name
    re.compile(r"\bsecurity\s+find-generic-password\b"),
    re.compile(r"dangerously-skip-permissions"),
    re.compile(r"bypassPermissions"),
    # 002 (Constitution IV, FR-040): the one mode Rubban may pass is plan mode, written exactly
    # as the literal "--permission-mode=plan"; any other spelling or value is refused.
    re.compile(r'--permission-mode(?!=plan")'),
    re.compile(r"permissionDecision"),  # a hook must never decide a permission (IV)
]
GIT_WRITE_VERBS = {
    "commit", "push", "checkout", "switch", "reset", "stash", "branch", "tag", "merge", "rebase",
    "config", "add", "rm", "mv", "restore", "clean", "cherry-pick", "revert", "am", "apply",
    "pull", "fetch", "init", "clone", "worktree", "submodule", "update-ref", "update-index",
    "gc", "prune", "notes", "symbolic-ref", "filter-branch", "replace", "bisect", "lfs",
}  # fmt: skip


def scan_imports(source: str) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names if FORBIDDEN_IMPORTS.match(a.name)]
        elif (
            isinstance(node, ast.ImportFrom)
            and node.module
            and FORBIDDEN_IMPORTS.match(node.module)
        ):
            found.append(node.module)
    return found


def scan_text(source: str) -> list[str]:
    return [p.pattern for p in FORBIDDEN_TEXT if p.search(source)]


def _git_constants(tree: ast.AST) -> set[str]:
    """Names bound to "git" or to a git executable lookup (GIT = "git", GIT = which("git"))."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and _is_git_token(node.value, set()):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
    return names


def _is_git_token(node: ast.AST, git_names: set[str]) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value == "git" or node.value.endswith("/git")
    if isinstance(node, ast.Name):
        return node.id in git_names
    if isinstance(node, ast.Attribute):  # self.git, cfg.git_exe
        return "git" in node.attr.lower()
    if isinstance(node, ast.Call):  # shutil.which("git"), str(...), etc.
        return any(_is_git_token(a, git_names) for a in node.args)
    return False


def scan_git_writes(source: str) -> list[str]:
    """Any argv (list/tuple) holding a git executable token AND a write verb, in any position,
    however the executable is spelled; plus shell strings starting with ``git <write verb>``."""
    tree = ast.parse(source)
    git_names = _git_constants(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            # [GIT] + ["push"]: judge the concatenation as one argv
            parts = [node.left, node.right]
            elts = [e for p in parts if isinstance(p, (ast.List, ast.Tuple)) for e in p.elts]
            if (
                any(_is_git_token(e, git_names) for e in elts)
                and {
                    e.value
                    for e in elts
                    if isinstance(e, ast.Constant) and isinstance(e.value, str)
                }
                & GIT_WRITE_VERBS
            ):
                found.append("concatenated argv with git + write verb")
        if isinstance(node, ast.JoinedStr):
            text = " ".join(
                v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "X"
                for v in node.values
            )
            node = ast.Constant(value=text)
        if isinstance(node, (ast.List, ast.Tuple)):
            elts = [e.value if isinstance(e, ast.Starred) else e for e in node.elts]
            has_git = any(_is_git_token(e, git_names) for e in elts)
            verbs = {
                e.value for e in elts if isinstance(e, ast.Constant) and isinstance(e.value, str)
            } & GIT_WRITE_VERBS
            if has_git and verbs:
                found.append(f"argv with git + {sorted(verbs)}")
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            tokens = node.value.replace(";", " ").replace("&&", " ").split()
            for i, tok in enumerate(tokens):
                if tok == "git" or tok.endswith("/git"):
                    if GIT_WRITE_VERBS & set(tokens[i + 1 :]):
                        found.append(node.value)
                    break
    return found


BAD = """
import anthropic
from claude_agent_sdk import query
URL = "https://api.anthropic.com/v1/messages"
CREDS = "~/.claude/.credentials.json"
ARGV = ["claude", "--dangerously-skip-permissions"]
subprocess.run(["git", "commit", "-m", "x"])
os.system("git push origin main")
subprocess.run([shutil.which("git"), "commit"])
GIT = "git"
subprocess.run([GIT, "push"])
subprocess.run(["git", "gc"])
os.system("git -C /repo push")
os.system("git --git-dir=/r/.git commit -m x")
os.system(f"git -C {repo} push")
subprocess.run([GIT] + ["push"])
subprocess.run([self.git, "commit"])
"""


def test_scanners_catch_known_bad() -> None:
    assert len(scan_imports(BAD)) == 2
    assert len(scan_text(BAD)) >= 3
    assert len(scan_git_writes(BAD)) >= 10


def test_only_the_exact_plan_mode_literal_is_allowed() -> None:
    assert scan_text('argv.append("--permission-mode=plan")') == []
    for bad in (
        'argv.append("--permission-mode=auto")',
        'argv.append(f"--permission-mode={mode}")',
        'argv += ["--permission-mode", "plan"]',
        'argv.append("--permission-mode=planx")',
    ):
        assert scan_text(bad), bad


def test_scanners_allow_read_only_git() -> None:
    assert scan_git_writes('subprocess.run(["git", "rev-parse", "--show-toplevel"])') == []


def test_src_has_no_forbidden_calls() -> None:
    problems: list[str] = []
    for f in SRC.rglob("*.py"):
        text = f.read_text("utf-8")
        rel = f.relative_to(SRC)
        problems += [f"{rel}: import {x}" for x in scan_imports(text)]
        problems += [f"{rel}: text {x}" for x in scan_text(text)]
        problems += [f"{rel}: git write {x}" for x in scan_git_writes(text)]
    assert problems == []


def test_dependencies_have_no_anthropic_sdk() -> None:
    lock = (SRC.parents[1] / "uv.lock").read_text("utf-8")
    assert not re.search(r'^name = "(anthropic|claude-agent-sdk|claude-code-sdk)"$', lock, re.M)


# --- FR-041: only a user's board or CLI action starts, resumes or stops a conversation --------

# What hooks and messages reach: the hook forwarder, ingest (and the plan capture it runs), and
# the composer that delivers messages. None may load or call the launch module.
MESSAGE_PATH = ("rubban.hookfwd", "rubban.service.ingest", "rubban.service.composer",
                "rubban.service.plans")  # fmt: skip
LAUNCHERS = ("rubban.launch.conversation", "rubban.launch.lead", "rubban.launch.project",
             "rubban.service.runner", "rubban.cli")  # fmt: skip
LAUNCH_CALLS = {
    "start", "resume", "branch", "related", "implement", "start_lead_plan", "stop",
    "create_session", "add_window", "add_window_argv", "kill_window", "kill_session",
    "start_detached",
}  # fmt: skip
# The board routes that carry a user's message or answer into a session.
MESSAGE_ROUTES = {"room_send", "compose", "conversation_compose", "permission"}


def launch_calls(tree: ast.AST) -> list[str]:
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name in LAUNCH_CALLS:
                out.append(f"{name}()")
    return out


def test_launch_call_scanner_catches_known_bad() -> None:
    bad = "conv.start(locs, conn, ws, member='api')\ntmux.kill_window(s, 'claude', ws)\n"
    assert launch_calls(ast.parse(bad)) == ["start()", "kill_window()"]


def test_the_message_path_never_loads_the_launch_module() -> None:
    import subprocess
    import sys

    code = (
        f"import sys\nimport {', '.join(MESSAGE_PATH)}\n"
        f"print(','.join(m for m in sys.modules if m.startswith({LAUNCHERS!r})))"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert r.stdout.strip() == ""


def test_the_message_path_never_starts_resumes_or_stops() -> None:
    problems: list[str] = []
    for mod in MESSAGE_PATH:
        f = SRC.joinpath(*mod.split(".")[1:]).with_suffix(".py")
        problems += [f"{mod}: {x}" for x in launch_calls(ast.parse(f.read_text("utf-8")))]
    app = ast.parse((SRC / "service" / "app.py").read_text("utf-8"))
    routes = [
        n for n in ast.walk(app)
        if isinstance(n, ast.AsyncFunctionDef | ast.FunctionDef) and n.name in MESSAGE_ROUTES
    ]  # fmt: skip
    assert {r.name for r in routes} == MESSAGE_ROUTES  # the scan really looked at each route
    problems += [f"app.{r.name}: {x}" for r in routes for x in launch_calls(r)]
    assert problems == []


# --- 008 (FR-004, SC-003, research U7): the usage path stays on the local Unix socket --------

# The status-line wrapper runs in every session, and the usage module reads what it sent: their
# own code may reach nothing but Rubban's ingest socket, and never runs git.
USAGE_PATH = ("statusfwd.py", "service/usage.py")
NETWORK_MODULES = re.compile(
    r"^(http|urllib|urllib3|requests|httpx|aiohttp|ftplib|smtplib|poplib|imaplib|nntplib|"
    r"telnetlib|xmlrpc|websocket|websockets|ssl|socketserver)(\.|$)"
)
NETWORK_CALLS = {"create_connection", "getaddrinfo", "gethostbyname", "open_connection",
                 "create_server", "socketpair", "fromfd"}  # fmt: skip


def scan_usage_path(source: str) -> list[str]:
    """Network modules, socket families other than AF_UNIX (a bare ``socket.socket()`` is
    AF_INET), host-name lookups, and any git command at all, read or write."""
    tree = ast.parse(source)
    git_names = _git_constants(tree)
    prose = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}  # docstrings
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [f"import {a.name}" for a in node.names if NETWORK_MODULES.match(a.name)]
        elif isinstance(node, ast.ImportFrom) and node.module:
            if NETWORK_MODULES.match(node.module):
                found.append(f"from {node.module}")
            if node.module == "socket":
                found += [f"from socket import {a.name}" for a in node.names
                          if a.name.startswith("AF_") and a.name != "AF_UNIX"]  # fmt: skip
        name = node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", None)
        if isinstance(name, str) and name.startswith(("AF_", "PF_")) and name != "AF_UNIX":
            found.append(f"family {name}")
        if isinstance(node, ast.Call):
            f = node.func
            called = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if called in NETWORK_CALLS:
                found.append(f"{called}()")
            if called == "socket":
                family = node.args[0] if node.args else next(
                    (k.value for k in node.keywords if k.arg == "family"), None)  # fmt: skip
                fam = family.attr if isinstance(family, ast.Attribute) else getattr(
                    family, "id", None)  # fmt: skip
                if fam != "AF_UNIX":
                    found.append("socket() without AF_UNIX")
        if isinstance(node, (ast.List, ast.Tuple)) and any(
            _is_git_token(e.value if isinstance(e, ast.Starred) else e, git_names)
            for e in node.elts
        ):
            found.append("argv with git")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in prose:
            tokens = node.value.replace(";", " ").replace("&&", " ").replace("|", " ").split()
            if any(t == "git" or t.endswith("/git") for t in tokens):
                found.append(f"git in {node.value!r}")
    return found


def _usage_sources() -> list[Path]:
    files = [SRC / rel for rel in USAGE_PATH if (SRC / rel).exists()]
    assert SRC / "statusfwd.py" in files  # the scan really looks at the wrapper
    return files


PLANTED = {
    "inet socket": "import socket\ns = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n",
    "default family": "import socket\ns = socket.socket()\n",
    "inet6 import": "from socket import AF_INET6\n",
    "tcp helper": "import socket\nsocket.create_connection(('example.org', 80))\n",
    "http module": "import http.client\n",
    "urllib": "from urllib.request import urlopen\n",
    "requests": "import requests\n",
    "git read": "import subprocess\nsubprocess.run(['git', 'status'])\n",
    "git shell": "import os\nos.system('cd /x && git log')\n",
    "git in a call": "import os\nos.system(f'git -C {os.sep} log')\n",
    "git by name": "GIT = shutil.which('git')\nsubprocess.run([GIT, 'diff'])\n",
}


@pytest.mark.parametrize("kind", list(PLANTED))
def test_the_usage_path_scan_fails_on_a_planted_bad_copy(kind: str) -> None:
    for f in _usage_sources():
        assert scan_usage_path(f.read_text("utf-8") + "\n" + PLANTED[kind]), (kind, f.name)


def test_the_usage_path_reaches_only_the_unix_socket() -> None:
    problems: list[str] = []
    for f in _usage_sources():
        problems += [f"{f.relative_to(SRC)}: {x}" for x in scan_usage_path(f.read_text("utf-8"))]
    assert problems == []


# --- 007 W4, W9.5: gh is reached through one allow-listed runner only ---------------------------

_PROCESS_MODULES = {"subprocess", "os", "asyncio", "pty", "multiprocessing"}
_PROCESS_CALLS = re.compile(
    r"^(run|Popen|call|check_call|check_output|getoutput|getstatusoutput|system|popen|fork"
    r"|forkpty|spawn\w*|exec\w*|posix_spawn\w*|create_subprocess_\w+|startfile)$"
)


def scan_prs_processes(source: str) -> list[str]:
    """Every way ``service/prs.py`` could start a process, except the one ``subprocess.run`` in
    its ``run`` (which checks the argv against ``ALLOWED`` first). Also a problem: that one
    call missing, or given a shell."""
    tree = ast.parse(source)
    found: list[str] = []
    aliases: dict[str, str] = {}  # import subprocess as sp
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in _PROCESS_MODULES:
                    aliases[a.asname or a.name] = a.name
        elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in (
            _PROCESS_MODULES
        ):
            found += [f"from {node.module} import {a.name}" for a in node.names
                      if _PROCESS_CALLS.match(a.name) or a.name == "*"]  # fmt: skip
    allowed: list[ast.Call] = []
    for fn in ast.walk(tree):
        inside = isinstance(fn, ast.FunctionDef) and fn.name == "run"
        if not inside:
            continue
        assert isinstance(fn, ast.FunctionDef)
        for node in ast.walk(fn):
            f = node.func if isinstance(node, ast.Call) else None
            if (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                    and aliases.get(f.value.id) == "subprocess" and f.attr == "run"):  # fmt: skip
                allowed.append(node)  # type: ignore[arg-type]
    if len(allowed) != 1:
        found.append(f"{len(allowed)} subprocess.run calls in run(), not exactly one")
    for call in allowed:
        shell = next((k.value for k in call.keywords if k.arg == "shell"), None)
        if not (isinstance(shell, ast.Constant) and shell.value is False):
            found.append("the runner's subprocess.run without shell=False")
    keep = {id(c) for c in allowed[:1]}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or id(node) in keep:
            continue
        f = node.func
        if isinstance(f, ast.Attribute) and _PROCESS_CALLS.match(f.attr):
            base = f.value
            root = base.id if isinstance(base, ast.Name) else None
            if root is not None and root in aliases:
                found.append(f"{aliases[root]}.{f.attr}")
        elif isinstance(f, ast.Name) and f.id in {"__import__", "eval", "exec"}:
            found.append(f.id)
        elif runtime_getattr(node):
            found.append("getattr with a runtime name")
    return found


PRS_PLANTED = {
    "popen": "def other():\n    subprocess.Popen(['gh', 'pr', 'merge'])\n",
    "second run": "def more():\n    subprocess.run(['gh', 'api', 'user'], shell=False)\n",
    "os.system": "import os\ndef x():\n    os.system('gh pr merge 1')\n",
    "imported name": "from subprocess import check_output\n",
    "aliased module": "import subprocess as sp\nsp.call(['gh'])\n",
    "asyncio": "import asyncio\nasync def y():\n    await asyncio.create_subprocess_exec('gh')\n",
    "exec": "import os\nos.execv('/bin/sh', ['sh'])\n",
    "dynamic": "import subprocess\ngetattr(subprocess, NAME)(['gh'])\n",
}


def _prs_source() -> str:
    return (SRC / "service" / "prs.py").read_text("utf-8")


@pytest.mark.parametrize("kind", list(PRS_PLANTED))
def test_the_gh_runner_scan_fails_on_a_planted_call(kind: str) -> None:
    assert scan_prs_processes(_prs_source() + "\n" + PRS_PLANTED[kind]), kind


def test_the_gh_runner_scan_fails_when_the_runner_takes_a_shell() -> None:
    bad = _prs_source().replace("shell=False", "shell=True")
    assert bad != _prs_source() and scan_prs_processes(bad)


def test_prs_has_no_process_call_but_the_allow_listed_runner() -> None:
    assert scan_prs_processes(_prs_source()) == []
