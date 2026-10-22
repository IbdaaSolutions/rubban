"""Constitution IV for 002 (FR-019, contracts/hook-ingest.md "Launch argv"): every combination
of new / resume / branch, plan, brief, separate copy, model and Remote Control (off, on, titled)
yields no bypass flag and no permission mode other than ``plan``; presets cannot express anything
else."""

from __future__ import annotations

import ast
import itertools
import re
from pathlib import Path

import pytest

from rubban.config import models as cfg
from rubban.launch import argv as argv_mod
from tests.safety._ast_scan import SEND, SRC, direct_args, runtime_getattr, sources, text

SID, OLD = "01a15668-eac2-72fe-afa0-c2183fec0a5e", "01a15668-eac2-72fe-afa0-c2183fec0a5f"
KINDS = {
    "new": {"session_id": SID},
    "resume": {"resume": OLD},
    "branch": {"resume": OLD, "fork": True, "session_id": SID},
}
FORBIDDEN = ("dangerously", "bypass", "skip-permissions", "--allow", "auto", "dontask",
             "acceptedits", "manual")  # fmt: skip


RC_CHOICES: list[bool | str] = [False, True, "Reel review"]


@pytest.mark.parametrize(
    ("kind", "plan", "brief", "worktree", "model", "rc"),
    list(itertools.product(KINDS, [False, True], [False, True], [None, "fix-1"], [None, "opus"],
                           RC_CHOICES)),
)  # fmt: skip
def test_no_combination_bypasses_permissions(
    fake_claude_bin: Path, kind: str, plan: bool, brief: bool, worktree: str | None,
    model: str | None, rc: bool | str,
) -> None:  # fmt: skip
    argv = argv_mod.build(
        name="api", settings_file=Path("/x/s.json"), model=model, plan=plan, worktree=worktree,
        brief_file=Path("/x/brief.md") if brief else None,
        brief_docs=Path("/x/docs") if brief else None, remote_control=rc,
        **KINDS[kind],  # pyright: ignore[reportArgumentType]
    )  # fmt: skip
    remote = [a for a in argv if a.startswith(argv_mod.REMOTE_CONTROL_FLAG)]
    title = rc if isinstance(rc, str) else "api"
    assert remote == ([f"{argv_mod.REMOTE_CONTROL_FLAG}={title}"] if rc else []), argv
    rest = [a.lower() for a in argv[1:]]
    assert not any(f in a for a in rest for f in FORBIDDEN), argv
    modes = [a for a in rest if a.startswith("--permission-mode")]
    assert modes == (["--permission-mode=plan"] if plan else [])
    assert all((a.startswith("--") and "=" in a) or a == "--fork-session" for a in argv[1:])


def test_branch_needs_a_new_id_and_an_origin(fake_claude_bin: Path) -> None:
    with pytest.raises(ValueError, match="fork_needs_resume_and_session_id"):
        argv_mod.build(name="a", settings_file=Path("/s"), fork=True, session_id=SID)
    with pytest.raises(ValueError, match="fork_needs_resume_and_session_id"):
        argv_mod.build(name="a", settings_file=Path("/s"), fork=True, resume=OLD)
    with pytest.raises(ValueError, match="resume_and_session_id_need_fork"):
        argv_mod.build(name="a", settings_file=Path("/s"), resume=OLD, session_id=SID)


def test_presets_cannot_express_a_mode_or_bypass() -> None:
    fields = set(cfg.Preset.model_fields)
    assert fields == {"name", "mode", "model", "brief", "side_windows"}
    with pytest.raises(ValueError):
        cfg.Preset.model_validate({"name": "p", "mode": "bypassPermissions"})
    with pytest.raises(ValueError):
        cfg.Preset.model_validate({"name": "p", "permission_mode": "auto"})


# --- FR-043 (T077): nothing approves a plan or switches a mode by sending keys ----------------

KEYS_ALLOWED = {"send-keys", "-t", "Enter", "Escape"}  # the guarded answer's two keys only


def key_sends(source: str) -> list[str]:
    """Every ``send-keys`` call whose keys are anything but one literal Enter or Escape: a
    BTab (shift+tab cycles the permission mode), a digit (picks a dialog option), literal text
    (``-l``) or a key chosen at run time. Also ``send-keys`` (or its alias ``send``) anywhere but
    as a call's own argument (a list built to be passed on), and ``_run(*args)``, whose keys
    cannot be read (akhiq review round 3, W3)."""
    tree = ast.parse(source)
    direct = direct_args(tree)
    out: list[str] = []
    for node in ast.walk(tree):
        if text(node) in SEND and id(node) not in direct:
            out.append("send-keys outside a call")
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if getattr(f, "id", None) == "_run" and any(isinstance(a, ast.Starred) for a in node.args):
            out.append("_run(*args)")
        texts = [text(a) for a in node.args]
        consts = [t for t in texts if t is not None]
        if not set(SEND) & set(consts):
            continue
        others = [a for a, t in zip(node.args, texts, strict=True) if t is None]
        if not set(consts) <= KEYS_ALLOWED or len(others) > 1 or node.keywords:
            out.append(" ".join(consts))
        elif not {"Enter", "Escape"} & set(consts):
            out.append("send-keys without a literal key")
    return out


def test_key_scanner_catches_known_bad() -> None:
    bad = [
        '_run("send-keys", "-t", t, "BTab")',  # shift+tab: cycles to another permission mode
        '_run("send-keys", "-t", t, "2")',  # picks option 2 of a plan approval dialog
        '_run("send-keys", "-t", t, "-l", "yes")',
        '_run("send-keys", "-t", t, key)',
        '_run("send-keys", "-t", t, *keys)',
    ]
    for source in bad:
        assert key_sends(source), source
    assert key_sends('_run("send-keys", "-t", f"={s}:={w}", "Enter")') == []


# One narrow exception (002 research F-rc): Up, defined once in the tmux driver as ``press_up``,
# pressed only by the composer's Remote Control "Turn off", in Claude Code's Remote Control status
# panel, after the panel was verified on screen. That panel is not a permission, mode or plan
# dialog, so no permission is ever answered with it (Constitution IV).
UP_DEFINED_IN = Path("launch/tmux.py")
UP_PRESSED_IN = (Path("service/composer.py"), "remote_control_off")


def _outer_functions(tree: ast.AST) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    """Functions not written inside another function (module level or class methods)."""
    out: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            out.append(node)
        else:
            out += _outer_functions(node)
    return out


def up_presses(source: str) -> list[str]:
    """The functions that reach ``press_up`` (or send a raw Up), by name. A reference inside a
    nested function counts for the outer function it is written in, so ``remote_control_off``
    may hand ``tmux.press_up`` to the composer's guarded key helper, and nothing else may."""
    tree = ast.parse(source)
    out = [fn.name for fn in _outer_functions(tree) for _ in _ups(fn)]
    if len(_ups(tree)) > len(out):
        out.append("<module>")  # outside any function (module or class level, a lambda)
    return out


def _ups(tree: ast.AST) -> list[ast.AST]:
    """Every way to reach an Up: a reference to ``press_up`` (called or not: ``k = tmux.press_up;
    k(s)``), its name spelled as a string (``getattr``), a ``getattr`` with a name chosen at run
    time, a ``send-keys`` call with "Up", and a list or tuple holding both, built to be passed on
    (akhiq review round 3, W3)."""
    found: list[ast.AST] = []
    for node in ast.walk(tree):
        ref = node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", None)
        imported = [a.name for a in node.names] if isinstance(node, ast.ImportFrom) else []
        named = isinstance(node, ast.Attribute | ast.Name) and ref == "press_up"
        if named or "press_up" in imported or text(node) == "press_up":
            found.append(node)
        elif isinstance(node, ast.Call | ast.List | ast.Tuple | ast.Set):
            items = node.args if isinstance(node, ast.Call) else node.elts
            texts = {text(a) for a in items}
            if set(SEND) & texts and "Up" in texts:
                found.append(node)
            if isinstance(node, ast.Call) and runtime_getattr(node):
                found.append(node)
    return found


def test_up_scanner_catches_known_bad() -> None:
    assert up_presses("def f(s):\n    tmux.press_up(s)\n") == ["f"]
    assert up_presses('def g(t):\n    _run("send-keys", "-t", t, "Up")\n') == ["g"]
    assert key_sends('_run("send-keys", "-t", t, "Up")')  # outside the driver: refused
    # A press inside a nested function counts for the function it is written in: allowed only
    # inside remote_control_off, and caught under its outer name anywhere else.
    nested = "    def look_then_press(k):\n        tmux.press_up(s)\n"
    assert up_presses(f"class C:\n  async def remote_control_off(s):\n{nested}") == [
        "remote_control_off"
    ]
    assert up_presses(f"class C:\n  async def deliver(s):\n{nested}") == ["deliver"]
    assert up_presses("def look_then_press(k):\n    tmux.press_up(s)\n") == ["look_then_press"]
    assert up_presses("press = lambda s: tmux.press_up(s)\n") == ["<module>"]


# Aliasing that hid an Up from a scanner that looked at calls only (akhiq review round 3, W3).
UP_EVASIONS = [
    "def f(s, w):\n    send = tmux.press_up\n    send(s, w)\n",
    'def f(t):\n    args = ["send-keys", "-t", t, "Up"]\n    _run(*args)\n',
    'def f(s, w):\n    getattr(tmux, "press_" + "up")(s, w)\n',
    "def f(s, w):\n    getattr(tmux, name)(s, w)\n",
    "from rubban.launch.tmux import press_up\n",
]


@pytest.mark.parametrize("source", UP_EVASIONS)
def test_up_scanner_catches_aliased_presses(source: str) -> None:
    assert up_presses(source), source


@pytest.mark.parametrize(
    "source",
    [
        'args = ["send-keys", "-t", t, "BTab"]\n_run(*args)\n',
        '_run("send", "-t", t, "BTab")\n',  # tmux's own alias for send-keys
        '_run("send-" + "keys", "-t", t, "BTab")\n',
        "_run(*keys)\n",
    ],
)
def test_key_scanner_catches_aliased_sends(source: str) -> None:
    assert key_sends(source), source


# A second narrow exception (010 FR-020): ``leave_copy_mode`` in the tmux driver gives tmux copy
# mode its own ``cancel`` command (``send-keys -X cancel``), only while the pane is in copy mode
# (``#{pane_mode}``). ``-X`` is a copy-mode command, never a key typed into the program, and out
# of a mode tmux refuses it and sends nothing (MEASURED, specs/010-palettes-and-phone/plan.md).
# Exactly that form, in that file: any other ``-X`` command, or a key beside it, is still refused.
COPY_CANCEL = "send-keys -t -X cancel"


def unexpected_sends(rel: Path, source: str) -> list[str]:
    found = key_sends(source)
    if rel == UP_DEFINED_IN:
        # press_up's own definition, and leave_copy_mode's cancel.
        found = [x for x in found if x not in ("send-keys -t Up", COPY_CANCEL)]
    return [f"{rel}: {x}" for x in found]


def test_copy_cancel_exemption_is_exactly_one_form_in_one_file() -> None:
    cancel = '_run("send-keys", "-t", target, "-X", "cancel")\n'
    assert unexpected_sends(UP_DEFINED_IN, cancel) == []
    assert unexpected_sends(Path("service/terminal.py"), cancel)  # anywhere else: refused
    for planted in [
        '_run("send-keys", "-t", target, "-X", "copy-pipe-and-cancel")\n',
        '_run("send-keys", "-t", target, "-X", "send-keys")\n',
        '_run("send-keys", "-t", target, "-X", "cancel", "Enter")\n',
        '_run("send-keys", "-t", target, "-X", "cancel", "2")\n',
        '_run("send-keys", "-t", target, "-X", "Enter")\n',
        '_run("send-keys", "-t", target, "-X", cmd)\n',
        '_run("send-keys", "-t", target, "BTab")\n',
    ]:
        assert unexpected_sends(UP_DEFINED_IN, planted), planted


def test_no_code_sends_a_mode_switch_or_an_option_key() -> None:
    bad: list[str] = []
    for f in sources():
        bad += unexpected_sends(f.relative_to(SRC), f.read_text("utf-8"))
    assert bad == []


def test_up_is_pressed_only_to_disconnect_remote_control() -> None:
    where = [(f.relative_to(SRC), fn) for f in sources()
             for fn in up_presses(f.read_text("utf-8"))]  # fmt: skip
    assert sorted(set(where)) == sorted([UP_PRESSED_IN, (UP_DEFINED_IN, "press_up")])


def test_pastes_are_always_bracketed() -> None:
    """A bracketed paste never answers a dialog (research E16); a bare one would type into it."""
    calls = [
        n for f in sources() for n in ast.walk(ast.parse(f.read_text("utf-8")))
        if isinstance(n, ast.Call)
        and "paste-buffer" in [a.value for a in n.args if isinstance(a, ast.Constant)]
    ]  # fmt: skip
    assert calls, "the paste primitive was not found: the scan would prove nothing"
    for n in calls:
        assert "-p" in [a.value for a in n.args if isinstance(a, ast.Constant)]


def test_the_board_can_answer_no_plan_approval_and_no_mode_switch() -> None:
    """The only answer path (Constitution IV exception) knows one measured dialog, Bash, and
    only with "1. Yes" selected; an ExitPlanMode dialog, or the option that switches mode, is
    never recognised, so no key is ever sent for it."""
    from rubban.service import composer
    from tests.contract.test_permission import COMMAND, dialog

    assert set(composer.SUPPORTED_TOOLS) == {"Bash"}
    plan_dialog = "\n".join([
        "─" * 60, " Ready to code?", "", " Here is Claude's plan:", "  1. Add the endpoint", "",
        " Would you like to proceed?", "", " ❯ 1. Yes, and auto-accept edits",
        "   2. Yes, and manually approve edits", "   3. No, keep planning", "",
    ])  # fmt: skip
    for tool in ("ExitPlanMode", "exit_plan_mode", "Bash"):
        assert composer.parse_dialog(plan_dialog, tool, COMMAND) is None
    for tool in ("ExitPlanMode", "EnterPlanMode"):
        assert composer.parse_dialog(dialog(), tool, COMMAND) is None  # never by another name
    shown = composer.parse_dialog(dialog(cursor=3), "Bash", COMMAND)  # "switch to auto mode"
    assert shown is None or not shown.yes_selected


def test_settings_carry_no_permission_setting() -> None:
    from rubban.launch import settings

    data = settings.build(hook="h", excludes=[], plans_directory="./plans/x", remote_control=True)
    assert set(data) == {
        "claudeMdExcludes", "hooks", "plansDirectory", "tui", "remoteControlAtStartup",
    }  # fmt: skip
    assert data["remoteControlAtStartup"] is True
    assert data["tui"] == "default"  # the screen Rubban reads before any key (research F-tui)


# --- separate copies (T088, Constitution II v1.5.0): Rubban never removes or moves a copy -------

_REMOVERS = {"rmtree", "unlink", "rmdir", "removedirs", "remove", "rename", "replace", "move"}
_COPY_NAMES = {"copy", "copy_folder", "WORKTREES", "worktree", "copy_path"}


def copy_removals(source: str) -> list[str]:
    """Calls that delete or move something reached through a copy's path or name."""
    out: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        if name not in _REMOVERS:
            continue
        for part in ast.walk(node):
            hit = (
                (isinstance(part, ast.Name) and part.id in _COPY_NAMES)
                or (isinstance(part, ast.Attribute) and part.attr in _COPY_NAMES)
                or (isinstance(part, ast.Constant) and "worktrees" in str(part.value))
            )
            if hit:
                out.append(f"{name}() on line {node.lineno}")
                break
    return out


def test_copy_removal_scanner_catches_known_bad() -> None:
    bad = [
        "shutil.rmtree(copy_folder(m.path, slug))",
        "(m.path / WORKTREES / slug).unlink()",
        "os.rmdir(str(copy))",
        "shutil.rmtree(folder / '.claude' / 'worktrees')",
        "os.rename(c.worktree, 'x')",
    ]
    for source in bad:
        assert copy_removals(source), source
    assert copy_removals("shutil.rmtree(locs.plan_versions / cid)") == []


def test_no_code_removes_or_moves_a_copy() -> None:
    bad = [f"{f.relative_to(SRC)}: {x}" for f in sources()
           for x in copy_removals(f.read_text("utf-8"))]  # fmt: skip
    assert bad == []


def test_only_the_launch_module_names_where_copies_live() -> None:
    """The copy path is defined once (argv.py) and reached through ``copy_folder``; nothing else
    spells it out, so the scan above sees every use."""
    path = re.compile(r'"\.claude"\)?\s*/\s*"worktrees"|\.claude/worktrees')
    spelled = [str(f.relative_to(SRC)) for f in sources()
               if path.search(f.read_text("utf-8"))]  # fmt: skip
    assert spelled == ["launch/argv.py"]
    assert path.search('x = member / ".claude" / "worktrees" / slug')
