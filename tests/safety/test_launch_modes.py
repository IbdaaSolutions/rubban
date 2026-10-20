"""Constitution IV for 002 (FR-019, contracts/hook-ingest.md "Launch argv"): every combination
of new / resume / branch, plan, brief, separate copy and model yields no bypass flag and no
permission mode other than ``plan``; presets cannot express anything else."""

from __future__ import annotations

import ast
import itertools
import re
from pathlib import Path

import pytest

from rubban.config import models as cfg
from rubban.launch import argv as argv_mod

SID, OLD = "01a15668-eac2-72fe-afa0-c2183fec0a5e", "01a15668-eac2-72fe-afa0-c2183fec0a5f"
KINDS = {
    "new": {"session_id": SID},
    "resume": {"resume": OLD},
    "branch": {"resume": OLD, "fork": True, "session_id": SID},
}
FORBIDDEN = ("dangerously", "bypass", "skip-permissions", "--allow", "auto", "dontask",
             "acceptedits", "manual")  # fmt: skip


@pytest.mark.parametrize(
    ("kind", "plan", "brief", "worktree", "model"),
    list(itertools.product(KINDS, [False, True], [False, True], [None, "fix-1"], [None, "opus"])),
)
def test_no_combination_bypasses_permissions(
    fake_claude_bin: Path, kind: str, plan: bool, brief: bool, worktree: str | None,
    model: str | None,
) -> None:  # fmt: skip
    argv = argv_mod.build(
        name="api", settings_file=Path("/x/s.json"), model=model, plan=plan, worktree=worktree,
        brief_file=Path("/x/brief.md") if brief else None,
        brief_docs=Path("/x/docs") if brief else None,
        **KINDS[kind],  # pyright: ignore[reportArgumentType]
    )  # fmt: skip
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

SRC = Path(__file__).resolve().parents[2] / "src" / "rubban"
KEYS_ALLOWED = {"send-keys", "-t", "Enter", "Escape"}  # the guarded answer's two keys only


def key_sends(source: str) -> list[str]:
    """Every ``send-keys`` call whose keys are anything but one literal Enter or Escape: a
    BTab (shift+tab cycles the permission mode), a digit (picks a dialog option), literal text
    (``-l``) or a key chosen at run time."""
    out: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        consts = [a.value for a in node.args if isinstance(a, ast.Constant)]
        if "send-keys" not in consts:
            continue
        others = [a for a in node.args if not isinstance(a, ast.Constant)]
        if not set(consts) <= KEYS_ALLOWED or len(others) > 1 or node.keywords:
            out.append(" ".join(str(c) for c in consts))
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


def test_no_code_sends_a_mode_switch_or_an_option_key() -> None:
    bad = [f"{f.relative_to(SRC)}: {x}" for f in SRC.rglob("*.py")
           for x in key_sends(f.read_text("utf-8"))]  # fmt: skip
    assert bad == []


def test_pastes_are_always_bracketed() -> None:
    """A bracketed paste never answers a dialog (research E16); a bare one would type into it."""
    calls = [
        n for f in SRC.rglob("*.py") for n in ast.walk(ast.parse(f.read_text("utf-8")))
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

    data = settings.build(hook="h", excludes=[], plans_directory="./plans/x")
    assert set(data) == {"claudeMdExcludes", "hooks", "plansDirectory"}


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
    bad = [f"{f.relative_to(SRC)}: {x}" for f in SRC.rglob("*.py")
           for x in copy_removals(f.read_text("utf-8"))]  # fmt: skip
    assert bad == []


def test_only_the_launch_module_names_where_copies_live() -> None:
    """The copy path is defined once (argv.py) and reached through ``copy_folder``; nothing else
    spells it out, so the scan above sees every use."""
    path = re.compile(r'"\.claude"\)?\s*/\s*"worktrees"|\.claude/worktrees')
    spelled = [str(f.relative_to(SRC)) for f in SRC.rglob("*.py")
               if path.search(f.read_text("utf-8"))]  # fmt: skip
    assert spelled == ["launch/argv.py"]
    assert path.search('x = member / ".claude" / "worktrees" / slug')
