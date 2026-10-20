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
