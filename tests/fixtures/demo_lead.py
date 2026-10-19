"""A stand-in lead for the demo board (tests/fixtures/board_demo.py). No Claude, no network.

It reads what the board pastes into its tmux pane, one line per message, and answers through the
real ``rub-hook`` forwarder exactly as Claude Code's hooks would: UserPromptSubmit, then Stop with
``last_assistant_message``. The reply is canned and says so.

    python demo_lead.py <workspace> <ingest socket> <spool file>
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid

from rubban import hookfwd

PASTE_MARKS = re.compile(r"\x1b\[[0-9;]*[~A-Za-z]")  # bracketed-paste start/end sequences
MENTION = re.compile(r"(?<!\S)@([a-z0-9][a-z0-9-]*)")


def reply_for(line: str) -> str:
    names = MENTION.findall(line)
    if "all" in names:
        return (
            "(Demo lead) A real lead would now message every member through Claude Code's "
            "messaging and collect their answers here. No Claude runs behind this demo, so "
            "nothing was sent."
        )
    if names:
        return (
            f"(Demo lead) A real lead would now ask {', '.join(names)} and report their "
            "answers here. No Claude runs behind this demo, so nothing was sent."
        )
    return "(Demo lead) A real lead would answer you here. No Claude runs behind this demo."


def main(argv: list[str]) -> None:
    workspace, sock, spool = argv
    base = ["--ws", workspace, "--member", "lead", "--socket", sock, "--spool", spool]
    print("demo lead: canned replies, no Claude", flush=True)
    for raw in sys.stdin:
        line = PASTE_MARKS.sub("", raw).strip()
        if not line:
            continue
        prompt_id = str(uuid.uuid4())

        def fire(payload: dict[str, object], prompt_id: str = prompt_id) -> None:
            data = {"session_id": "demo-lead", "prompt_id": prompt_id, "cwd": os.getcwd()}
            hookfwd.run(base, json.dumps({**data, **payload}).encode())

        fire({"hook_event_name": "UserPromptSubmit", "prompt": line, "session_title": "lead"})
        time.sleep(2)  # "working" long enough to see on the board
        reply = reply_for(line)
        print(reply, flush=True)
        fire({"hook_event_name": "Stop", "last_assistant_message": reply})


if __name__ == "__main__":
    main(sys.argv[1:])
