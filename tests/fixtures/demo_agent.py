"""A stand-in agent for the demo board (tests/fixtures/board_demo.py). No Claude, no network.

It reads what the board pastes into its tmux pane, one line per message, and answers through the
real ``rub-hook`` forwarder exactly as Claude Code's hooks would: UserPromptSubmit, then Stop with
``last_assistant_message``. The reply is canned and says so. Used for the lead and every member.

    python demo_agent.py <workspace> <member or "lead"> <ingest socket> <spool file> <hook secret>
                         [dialog:<tool>] [norc]

With ``dialog:<tool>`` it starts by showing a stand-in for Claude Code's permission dialog, laid
out as measured (research E27): Enter allows, Escape denies, both reported through the hooks.
Without ``norc`` it prints Claude Code's "/remote-control is active" line, as a session started
with Remote Control does (research E17).
"""

from __future__ import annotations

import json
import os
import re
import sys
import termios
import time
import tty
import uuid

from rubban import hookfwd

PASTE_MARKS = re.compile(r"\x1b\[[0-9;]*[~A-Za-z]")  # bracketed-paste start/end sequences
MENTION = re.compile(r"(?<!\S)@([a-z0-9][a-z0-9-]*)")
DEMO = "No Claude runs behind this demo, so nothing was done."


def reply_for(member: str, line: str) -> str:
    if member != "lead":
        return f"(Demo {member}) A real {member} session would work on this now: “{line}”. {DEMO}"
    names = MENTION.findall(line)
    if "all" in names:
        return (
            "(Demo lead) A real lead would message every member and gather their answers here. "
            + DEMO
        )
    if names:
        who = ", ".join(names)
        return f"(Demo lead) A real lead would ask {who} and report their answers here. {DEMO}"
    return f"(Demo lead) A real lead would answer you here. {DEMO}"


DIALOG = (
    "\u2500" * 60
    + """
 {tool} command
 echo "demo command" > demo.txt
 Do you want to proceed?
 \u276f 1. Yes
   2. Yes, and always allow access to this folder from this project
   3. Yes, and switch to auto mode
   4. No
 Esc to cancel \u00b7 Tab to amend"""
)


def answer_dialog(member: str, tool: str, fire: object) -> None:
    """Show the stand-in dialog and wait for one key, like Claude Code (E16, E27)."""
    print(DIALOG.format(tool=tool), flush=True)
    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        while True:
            key = os.read(fd, 1)
            if key in (b"\r", b"\n"):
                print("\n(Demo) Allowed once: the command would run now.", flush=True)
                fire({"hook_event_name": "PreToolUse", "tool_name": tool})  # type: ignore[operator]
                time.sleep(1)
                reply = (
                    f"(Demo {member}) You allowed {tool} once; a real session would carry on now."
                )
                fire({"hook_event_name": "Stop", "last_assistant_message": reply})  # type: ignore[operator]
                return
            if key == b"\x1b":
                print("\n  Interrupted \u00b7 What should Claude do instead?", flush=True)
                fire({"hook_event_name": "PermissionDenied", "tool_name": tool})  # type: ignore[operator]
                reply = (
                    f"(Demo {member}) You denied {tool}; nothing ran. Tell me what to do instead."
                )
                fire({"hook_event_name": "Stop", "last_assistant_message": reply})  # type: ignore[operator]
                return
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)


def main(argv: list[str]) -> None:
    workspace, member, sock, spool, token = argv[:5]
    extras = argv[5:]
    dialog = next((x.removeprefix("dialog:") for x in extras if x.startswith("dialog:")), None)
    base = ["--ws", workspace, "--member", member, "--socket", sock, "--spool", spool,
            f"--token={token}"]  # fmt: skip
    # The top of a real session's scrollback is Claude Code's welcome box, "Claude Code v<ver>"
    # (002 research F-rc): without it Rubban cannot tell the scrollback is whole.
    print(f"demo {member}: Claude Code v0.0.0 stand-in, canned replies, no Claude", flush=True)
    # Claude Code's startup banner for --remote-control (001 research E17), with a made-up id,
    # so the board offers this session's "Open in Claude app" link as it does for a real one.
    # Only for a session started with it ("norc": started without, as docs is).
    link = "https://claude.ai/code/session_demo" + re.sub(r"[^A-Za-z0-9]", "", member).ljust(8, "0")
    if "norc" not in extras:
        print(
            f"  /remote-control is active \u00b7 Continue here, on your phone, or at {link}",
            flush=True,
        )
    prompt = "\u276f "  # Claude Code's input box marker: text sent from the board lands after it
    if dialog:

        def fire_seed(payload: dict[str, object]) -> None:
            data = {"session_id": f"demo-{member}", "prompt_id": "p2", "cwd": os.getcwd()}
            hookfwd.run(base, json.dumps({**data, **payload}).encode())

        answer_dialog(member, dialog, fire_seed)
    print(prompt, end="", flush=True)
    for raw in sys.stdin:
        line = PASTE_MARKS.sub("", raw).strip()
        if not line:
            continue
        prompt_id = str(uuid.uuid4())

        def fire(payload: dict[str, object], prompt_id: str = prompt_id) -> None:
            data = {"session_id": f"demo-{member}", "prompt_id": prompt_id, "cwd": os.getcwd()}
            hookfwd.run(base, json.dumps({**data, **payload}).encode())

        fire({"hook_event_name": "UserPromptSubmit", "prompt": line, "session_title": member})
        time.sleep(2)  # "working" long enough to see on the board
        reply = reply_for(member, line)
        print(reply, flush=True)
        fire({"hook_event_name": "Stop", "last_assistant_message": reply})
        print(prompt, end="", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
