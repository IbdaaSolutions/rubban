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


_IN_STRING = re.compile(
    rb"send-keys|(?:^|;\s*|\btmux\s+)send\s|\bsend\s+-"
    # What else puts bytes into a pane or runs something: a paste, a shell, a buffer filled for one.
    rb"|paste-buffer|\bpasteb\b|run-shell|pipe-pane|respawn-pane|load-buffer|set-buffer"
)


def _docstrings(tree: ast.AST) -> set[int]:
    bodies = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    return {
        id(n.body[0].value) for n in ast.walk(tree)
        if isinstance(n, bodies) and n.body and isinstance(n.body[0], ast.Expr)
    }  # fmt: skip


def sends_in_strings(tree: ast.AST) -> list[str]:
    """A tmux send, or another command in ``_IN_STRING``, spelled in a string, bytes or f-string
    part, anywhere but a docstring. A bare send is the call scan's own (``send-keys outside a
    call``)."""
    docs = _docstrings(tree)
    out: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Constant) or id(node) in docs:
            continue
        value = node.value
        raw = value.encode() if isinstance(value, str) else value
        if isinstance(raw, bytes) and value not in SEND and _IN_STRING.search(raw):
            out.append(f"in a string: {value!r}")
    return out


def key_sends(source: str) -> list[str]:
    """Every ``send-keys`` call whose keys are anything but one literal Enter or Escape: a
    BTab (shift+tab cycles the permission mode), a digit (picks a dialog option), literal text
    (``-l``) or a key chosen at run time. Also ``send-keys`` (or its alias ``send``) anywhere but
    as a call's own argument (a list built to be passed on), ``_run(*args)``, whose keys
    cannot be read (akhiq review round 3, W3), and either word inside any other string or f-string,
    since a control-mode line is only text (016)."""
    tree = ast.parse(source)
    direct = direct_args(tree)
    out = sends_in_strings(tree)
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
        'write(f"send-keys -t {pane} {keys}")',
        'write("select-window ; send -t %0 BTab")',
        'write(b"send-keys -t %0 2")',
        '_run("paste-buffer", "-t", t)',
        'write("select-window ; pasteb -t %0")',
        '_run("run-shell", cmd)',
        'write(f"pipe-pane -t {pane} {cmd}")',
        '_run("respawn-pane", "-t", t)',
        '_exec(["load-buffer", "-"], text)',
        'write(b"set-buffer yes")',
    ]
    for source in bad:
        assert key_sends(source), source
    assert key_sends('_run("send-keys", "-t", f"={s}:={w}", "Enter")') == []
    assert key_sends('write("pasteboard")') == []  # the macOS word, not tmux's alias
    paste = (
        "def paste(s, text):\n"
        '    _exec([*_base(), "load-buffer", "-b", buf, "-"], text)\n'
        '    _run("paste-buffer", "-p", "-d", "-b", buf, "-t", s)\n'
    )
    assert unexpected_sends(UP_DEFINED_IN, paste) == []  # tmux.paste's own form, in the driver only
    assert unexpected_sends(Path("service/terminal.py"), paste)
    for planted in (
        paste.replace('"-p", ', ""),  # a bare paste could answer a dialog
        paste.replace("def paste", "def other"),
        paste + 'def more(s):\n    _run("paste-buffer", "-p", "-d", "-b", b, "-t", s)\n',
    ):
        assert unexpected_sends(UP_DEFINED_IN, planted), planted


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


# A second narrow exception (016 FR-017, FR-018): the web terminal's one input line, an f-string
# in ``tmux.input_lines``: only hex bytes, to a pane id it checks. It is reached from one bridge
# method, and that method only from a browser frame that passed the route's checks, so the path
# carries only what a signed-in person pressed (Constitution IV). Exactly that form, once, there.
INPUT_FORM = "in a string: 'send-keys -t '"
INPUT_BUILDER = "input_lines"
INPUT_METHOD = "type_bytes"
BRIDGE = Path("service/termbridge.py")


def unexpected_sends(rel: Path, source: str) -> list[str]:
    found = key_sends(source)
    if rel == UP_DEFINED_IN:
        found = [x for x in found if x != "send-keys -t Up"]  # press_up's own definition
        if INPUT_FORM in found and _input_form_is_exact(source):
            found.remove(INPUT_FORM)
        if _paste_forms_are_exact(source):
            found = [x for x in found if x not in PASTE_FORMS]
    return [f"{rel}: {x}" for x in found]


def _input_form_is_exact(source: str) -> bool:
    """The f-string's literal parts are exactly the fixed form, and it sits in the one builder."""
    builders = [
        n for fn in _outer_functions(ast.parse(source)) if fn.name == INPUT_BUILDER
        for n in ast.walk(fn) if isinstance(n, ast.JoinedStr)
    ]  # fmt: skip
    return len(builders) == 1 and [
        v.value for v in builders[0].values if isinstance(v, ast.Constant)
    ] == ["send-keys -t ", " -H "]


# A third (research E16): ``tmux.paste``, the composer's one bracketed paste of a board message.
# Exactly these literals, once each, in that function: ``test_pastes_are_always_bracketed`` holds
# the ``-p``, and the composer's guards decide when it is called.
PASTE_FN = "paste"
PASTE_LITERALS = (["load-buffer", "-b", "-"], ["paste-buffer", "-p", "-d", "-b", "-t"])
PASTE_FORMS = {f"in a string: {forms[0]!r}" for forms in PASTE_LITERALS}


def _paste_forms_are_exact(source: str) -> bool:
    tree = ast.parse(source)
    words = {forms[0] for forms in PASTE_LITERALS}
    everywhere = [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and n.value in words]
    fns = [fn for fn in _outer_functions(tree) if fn.name == PASTE_FN]
    if len(fns) != 1 or len(everywhere) != len(words):
        return False
    held: list[list[object]] = []
    for n in ast.walk(fns[0]):
        items = n.args if isinstance(n, ast.Call) else n.elts if isinstance(n, ast.List) else []
        values = [a.value for a in items if isinstance(a, ast.Constant)]
        if values and values[0] in words:
            held.append(values)
    return len(held) == len(words) and all(forms in held for forms in PASTE_LITERALS)


def references(source: str, name: str) -> list[str]:
    """The outer functions that name ``name``, by attribute, name or string; "<module>" if outside
    any function. Enough to hold the builder and the bridge's method to their one caller."""

    def uses(tree: ast.AST) -> int:
        return sum(
            (isinstance(n, ast.Attribute) and n.attr == name)
            or (isinstance(n, ast.Name) and n.id == name)
            or text(n) == name
            or (isinstance(n, ast.ImportFrom) and name in [a.name for a in n.names])
            for n in ast.walk(tree)
        )

    tree = ast.parse(source)
    out = [fn.name for fn in _outer_functions(tree) for _ in range(uses(fn))]
    if uses(tree) > len(out):
        out.append("<module>")
    return out


def test_input_exemption_is_exactly_one_form_in_one_file() -> None:
    good = 'def input_lines(pane, data):\n    return [f"send-keys -t {pane} -H {data.hex()}"]\n'
    assert unexpected_sends(UP_DEFINED_IN, good) == []
    assert unexpected_sends(Path("service/terminal.py"), good)  # anywhere else: refused
    for planted in [
        'def input_lines(pane, keys):\n    return [f"send-keys -t {pane} {keys}"]\n',
        'def input_lines(p, k):\n    return [f"send-keys -t {p} -H {k}", f"send-keys -t {k} -H"]\n',
        'def other(pane, k):\n    return f"send-keys -t {pane} -H {k}"\n',
        good + 'def more(p, k):\n    return f"send-keys -t {p} -H {k}"\n',
    ]:
        assert unexpected_sends(UP_DEFINED_IN, planted), planted


def test_input_line_carries_only_hex_for_a_checked_pane() -> None:
    from rubban.launch import tmux

    for line in tmux.input_lines("%12", bytes(range(256)) * 9 + b"; kill-server\n"):
        assert re.fullmatch(r"send-keys -t %12 -H [0-9a-f]{2}( [0-9a-f]{2})*", line), line
    for target in ("=a:=b", "%1 ; kill-server", "%1\n", ""):
        with pytest.raises(ValueError, match="pane"):
            tmux.input_lines(target, b"x")


def test_terminal_input_comes_only_from_a_persons_frame() -> None:
    """Nothing but the bridge's method builds an input line, and nothing but the socket's own
    frame handler (``bridge``) calls that method: no timer, hook, reconnect or service path."""
    builder = [(f.relative_to(SRC), fn) for f in sources()
               for fn in references(f.read_text("utf-8"), INPUT_BUILDER)]  # fmt: skip
    assert builder == [(BRIDGE, INPUT_METHOD)]
    method = [(f.relative_to(SRC), fn) for f in sources()
              for fn in references(f.read_text("utf-8"), INPUT_METHOD)]  # fmt: skip
    assert method == [(BRIDGE, "bridge")]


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
