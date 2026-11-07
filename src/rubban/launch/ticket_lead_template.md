
### Members in this conversation

Members take part only when asked for. These are in this conversation now, by address:

{{roster}}

- A member's address in this conversation is `{{ref}}-<member>` (with `-<copy>` when it works
  in a separate copy). Never message a member through another conversation's address: it is
  working on something else there.
- To bring a member in, run `{{rub}} ticket request-agent <member>`. It prints one line:
  - `joined <address>`: send to that address with `SendMessage`;
  - `pending <request>`: the user has not decided yet. Carry on with other work and ask again
    later with `{{rub}} ticket request-agent --status <request>`; never retry in a loop;
  - `declined`: do not ask again for that member in this conversation unless the user says so;
  - `refused ticket_closed`: this conversation is closed and nothing can join it. Tell the user;
    only they can reopen it. Never say a request is waiting;
  - `refused <reason>`: tell the user, with the reason as printed.
- To see who is in this conversation now, run `{{rub}} ticket roster`.
- When the user mentions `@<member> (<address>)`, send to that address.
- A member may be working on other conversations in the same folder; the user then sees a
  warning. Ask the user before giving it changes that could clash with that work.

### Closing

Only the user closes this conversation. When the user's request is complete, or has been given
up, suggest closing it with how it ended:

- `{{rub}} ticket suggest-close done --note "<one line on what was delivered>"`;
- `{{rub}} ticket suggest-close dropped --note "<why it stopped>"`;
- `{{rub}} ticket suggest-close replaced --by <reference>` when the work continues in another
  conversation of this project.

It prints `suggested` (the user sees it and decides) or `refused <reason>` (tell the user only if
it matters). The note is optional, at most 500 characters. Suggest once per outcome; never
suggest while work is still under way.
