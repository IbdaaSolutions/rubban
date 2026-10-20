"""A stand-in agent for the demo board (tests/fixtures/board_demo.py). No Claude, no network.

It reads what the board pastes into its tmux pane, one line per message, and answers through the
real ``rub-hook`` forwarder exactly as Claude Code's hooks would: UserPromptSubmit, then Stop with
``last_assistant_message``. The reply is canned and says so. Used for the lead and every member.

    python demo_agent.py <workspace> <member or "lead"> <ingest socket> <spool file> <hook secret>
                         [dialog:<tool>] [norc]

With ``dialog:<tool>`` it starts by showing a stand-in for Claude Code's permission dialog, laid
out as measured (research E27): Enter allows, Escape denies, both reported through the hooks.
Without ``norc`` its hooks carry a made-up Remote Control id, as Claude Code's do while a session
has an active Remote Control connection (002 research F-rc).
"""

from __future__ import annotations

import json
import os
import re
import sys
import termios
import threading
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


def announce(sock: str, base: list[str], member: str) -> None:
    deadline = time.monotonic() + 120
    while not os.path.exists(sock) and time.monotonic() < deadline:
        time.sleep(0.2)
    time.sleep(0.5)
    payload = {"hook_event_name": "Notification", "notification_type": "idle_prompt",
               "session_id": f"demo-{member}", "cwd": os.getcwd()}  # fmt: skip
    hookfwd.run(base, json.dumps(payload).encode())


def main(argv: list[str]) -> None:
    workspace, member, sock, spool, token = argv[:5]
    extras = argv[5:]
    dialog = next((x.removeprefix("dialog:") for x in extras if x.startswith("dialog:")), None)
    base = ["--ws", workspace, "--member", member, "--socket", sock, "--spool", spool,
            f"--token={token}"]  # fmt: skip
    print(f"demo {member}: Claude Code stand-in, canned replies, no Claude", flush=True)
    # Claude Code puts the connection's id in every hook's environment while Remote Control is
    # on (002 research F-rc). A made-up one, so the board offers this session's "Open in Claude
    # app" link as it does for a real one; none for a session started without it ("norc").
    if "norc" not in extras:
        rc = "session_demo" + re.sub(r"[^A-Za-z0-9]", "", member).ljust(8, "0")
        os.environ[hookfwd.BRIDGE_ENV] = rc
        # The demo's sessions start before its service does, and a spooled hook never carries
        # the id: once the service listens, one hook that moves no lane (an idle notification,
        # as Claude Code sends) reports the connection, as a real session's next hook would. Not
        # while a permission request is open (``dialog``): no idle notice follows one.
        if not dialog:
            threading.Thread(target=announce, args=(sock, base, member), daemon=True).start()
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
        print("\u2736 Working\u2026", flush=True)  # a running turn's own line, as Claude Code's
        time.sleep(2)  # "working" long enough to see on the board
        reply = reply_for(member, line)
        print(reply, flush=True)
        fire({"hook_event_name": "Stop", "last_assistant_message": reply})
        print(prompt, end="", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
