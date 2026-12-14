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
import struct
import sys
import termios
import threading
import time
import tty
import uuid
import zlib

from rubban import hookfwd

PASTE_MARKS = re.compile(r"\x1b\[[0-9;]*[~A-Za-z]")  # bracketed-paste start/end sequences
PASTE_START, PASTE_END = "\x1b[200~", "\x1b[201~"
MENTION = re.compile(r"(?<!\S)@([a-z0-9][a-z0-9-]*)")
DEMO = "No Claude runs behind this demo, so nothing was done."


# A member reply's Markdown (004 US5, research P4): every element the board renders, a raw
# <script> line that must stay inert text, and an Arabic sentence with an LTR command inside.
MARKDOWN = """

## What a reply can hold

- a list item with `inline code`
- a [link](https://example.com)

```
uv run pytest
```

| Step | State |
|------|-------|
| tests | passed |

<script>alert(1)</script>

هذه جملة تجريبية، والأمر `uv run pytest` يبقى من اليسار إلى اليمين."""
# 019 US5: asked to "show wide", a member answers with a table and a code line wider than the
# conversation's centred column, to see how far they may reach.
WIDE = "\n".join(
    [
        "",
        "",
        "| Route | Method | Handler | Auth | Rate limit | Cache | Owner | Tests | Coverage "
        "| Status |",
        "|-------|--------|---------|------|------------|-------|-------|-------|----------|--------|",
        "| /api/checkout | POST | checkout.create | session | 30/min | none | app | 14 | 92% "
        "| ready |",
        "| /api/checkout/{id} | GET | checkout.read | session | 120/min | 30 s | app | 9 | 88% "
        "| ready |",
        "| /api/checkout/{id}/pay | POST | payments.capture | session + 2FA | 10/min | none "
        "| billing | 21 | 95% | review |",
        "",
        "```",
        'uv run pytest tests/test_checkout.py tests/test_payments.py -k "capture and not slow" '
        "--maxfail=1 -n auto --cov=src/checkout --cov-report=term-missing",
        "```",
    ]
)
# 019: asked to "show formats", a member answers with every common Markdown shape a Claude reply
# uses, to see each one rendered: headings, emphasis, lists, tasks, quotes, code in several
# languages with comments, a diff, a table with aligned columns, a footnote and an HTML comment.
FORMATS = """

# Checkout review

The change is **ready**, with one *small* caveat and one ~~removed~~ step. Run `uv sync` first; see
[the PR](https://example.com/pr/42) for context.[^1]

## What changed

1. A new route, `POST /api/checkout`
   - validated with a schema
   - behind the `checkout_v2` flag
2. One migration
3. Tests for both

- [x] Route and handler
- [ ] Docs page

> **Note:** the payment step still calls the old client.
>
> > Nested: it is replaced in the next PR.

### Code

```python
# Create a checkout session for the cart.
def create(cart: Cart) -> Session:
    total = sum(item.price for item in cart.items)  # in cents
    return Session(total=total, currency="EUR")
```

```ts
// The board's call, typed.
export async function checkout(cart: Cart): Promise<Session> {
  const res = await fetch("/api/checkout", { method: "POST", body: JSON.stringify(cart) });
  return res.json() as Promise<Session>; /* never cached */
}
```

```bash
# run the checkout tests only
uv run pytest tests/test_checkout.py -q   # about 2 s
```

```json
{ "id": "chk_42", "total": 1999, "currency": "EUR", "paid": false }
```

```diff
- client = OldPayments()
+ client = Payments(timeout=10)
```

```
plain block with no language
```

| Step | Owner | Time | Done |
|:-----|:-----:|-----:|:----:|
| Route | app | 2 h | yes |
| Migration | app | 30 min | no |

---

<!-- a hidden note the reader should not see -->

هذه فقرة عربية فيها أمر `uv run pytest` ومسار `/api/checkout` يبقيان من اليسار إلى اليمين.

[^1]: The PR description has the full plan."""
# 004 US4 (research P4): two files this stand-in made in its own folder at start, one path
# outside the folder and one that does not exist; only the first two become file chips.
FILES = (
    "\n\nI made `out/promo.png` and `notes/summary.txt`. Not shown as files: `../outside.txt`"
    " and `missing.png`."
)
# PreToolUse / PostToolUse for these before each Stop (004 US3): the board's progress line.
TOOLS = ("Read", "Grep", "Bash")
TOOL_GAP = 0.5


def reply_for(member: str, line: str) -> str:
    if member != "lead":
        opening = f"(Demo {member}) A real {member} session would work on this now: “{line}”."
        asked = line.lower()
        body = MARKDOWN + FILES
        if "show wide" in asked:
            body = WIDE
        elif "show formats" in asked:
            body = FORMATS
        return f"{opening} {DEMO}{body}"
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


def png() -> bytes:
    """A 1x1 PNG, made here so the demo holds no binary file."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    pixel = zlib.compress(b"\x00\x1f\x6f\xb4")
    body = chunk(b"IHDR", header) + chunk(b"IDAT", pixel) + chunk(b"IEND", b"")
    return b"\x89PNG\r\n\x1a\n" + body


def make_files() -> None:
    """What a real member might have produced: in its own (temporary) folder, as Claude Code
    would, never by Rubban. Only when absent, so a start or a Restart never changes a file's
    modified time (007: studio's ``out/promo.png`` keeps the version the demo seeded)."""
    os.makedirs("out", exist_ok=True)
    os.makedirs("notes", exist_ok=True)
    promo = os.path.join("out", "promo.png")
    if not os.path.exists(promo):
        with open(promo, "wb") as f:
            f.write(png())
    summary = os.path.join("notes", "summary.txt")
    if not os.path.exists(summary):
        with open(summary, "w", encoding="utf-8") as f:
            f.write("Demo summary: invented text for the board's file preview.\n")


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
    # Ask the terminal for bracketed paste, as Claude Code does, so tmux marks the board's pastes.
    print("\x1b[?2004h", end="", flush=True)
    # The terminal must not echo the paste marks as visible "^[[200~": Claude Code's own input box
    # never shows them, and a typed command must be all the box holds (006 Compact).
    if sys.stdin.isatty():
        attrs = termios.tcgetattr(sys.stdin.fileno())
        attrs[3] &= ~termios.ECHOCTL
        termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, attrs)
    print(f"demo {member}: Claude Code stand-in, canned replies, no Claude", flush=True)
    if member != "lead":
        make_files()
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
    pending = ""
    for raw in sys.stdin:
        # A bracketed paste may hold newlines (a message with image paths, 006): as in Claude
        # Code, they stay in the input box until the paste has ended and Enter is pressed.
        pending += raw
        if pending.count(PASTE_START) > pending.count(PASTE_END):
            continue
        line = PASTE_MARKS.sub("", pending).strip()
        pending = ""
        if not line:
            continue
        prompt_id = str(uuid.uuid4())

        def fire(payload: dict[str, object], prompt_id: str = prompt_id) -> None:
            data = {"session_id": f"demo-{member}", "prompt_id": prompt_id, "cwd": os.getcwd()}
            hookfwd.run(base, json.dumps({**data, **payload}).encode())

        fire({"hook_event_name": "UserPromptSubmit", "prompt": line, "session_title": member})
        print("\u2736 Working\u2026", flush=True)  # a running turn's own line, as Claude Code's
        time.sleep(TOOL_GAP)  # "working" long enough to see on the board (2 s in all)
        for tool in TOOLS:
            fire({"hook_event_name": "PreToolUse", "tool_name": tool})
            time.sleep(TOOL_GAP)
            fire({"hook_event_name": "PostToolUse", "tool_name": tool})
        reply = reply_for(member, line.splitlines()[0])
        print(reply, flush=True)
        fire({"hook_event_name": "Stop", "last_assistant_message": reply})
        print(prompt, end="", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
