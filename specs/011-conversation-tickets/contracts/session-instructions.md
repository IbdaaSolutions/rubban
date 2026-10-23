# Contract: what launched sessions are told (model-facing)

English template assets under `src/rubban/launch/` (model-facing instructions, not UI catalogue
text, as `lead_template.md` today). Delivered with `--append-system-prompt-file` from a
Rubban-owned per-launch file (R7), never written into a member folder.

## `ticket_template.md` (every starting thread: lead or member)

- You are working on conversation `{{ref}}`. Your messaging address is `{{address}}`.
- **Title**: end each of your first three replies with one line, alone, exactly
  `[[title: <a short title for this conversation, in the user's language>]]`. After the third
  reply, stop adding it. Never put anything else on that line. The title line is data that Rubban
  reads, not text shown in a terminal: write it in plain Unicode exactly as the words are spelled,
  never through any display helper or script, and never ask permission for it (research H2).

## `ticket_lead_template.md` (lead threads only, after the above)

- Members join this conversation only when asked for. Current roster with addresses:
  `{{roster}}` (lines `address — member — state`).
- To bring a member in, run `{{rub}} ticket request-agent <member>`. It prints one line:
  - `joined <address>` → send to that address with `SendMessage`;
  - `pending <request>` → the user has not decided yet; continue with other work and ask again
    with `{{rub}} ticket request-agent --status <request>`; never retry in a loop;
  - `declined` → do not ask again for that member in this conversation unless the user says so;
  - `refused <reason>` → tell the user.
- To see the current roster, run `{{rub}} ticket roster`.
- When the user mentions `@member (address)`, send to that address.
- A member's address in this conversation is `{{ref}}-<member>` (with `-<copy>` when it works in
  a separate copy); `{{rub}} ticket roster` prints the exact addresses. Never message a member
  through another conversation's address.
- Running alongside: if a member works on other conversations in the same folder, the user sees
  a warning. Ask before giving it changes that could clash.

`{{rub}}` is the absolute path of the `rub` executable on this host, filled at launch (never in the
repo, Constitution X).

## Parsing rules (ingest)

- Title marker: last non-empty line of a recorded reply, regex
  `^\[\[title:\s*(.+?)\s*\]\]$`; the captured text is kept exactly; ignored if over 200
  characters or containing a control character; only for the starting thread, only replies 1–3, only while not
  settled and not user-titled. The reply text is stored unchanged.
