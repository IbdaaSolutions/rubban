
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
  - `refused <reason>`: tell the user.
- To see who is in this conversation now, run `{{rub}} ticket roster`.
- When the user mentions `@<member> (<address>)`, send to that address.
- A member may be working on other conversations in the same folder; the user then sees a
  warning. Ask the user before giving it changes that could clash with that work.
