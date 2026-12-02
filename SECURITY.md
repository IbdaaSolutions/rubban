# Security

Rubban starts real Claude Code sessions on your computer and can serve a board to your network,
so reports about it are taken seriously.

## Reporting a problem

Please report privately, not in a public issue: open the repository's **Security** tab and choose
**Report a vulnerability**. Say what you did, what happened and which version (`rub --version`).
You will get a reply there.

Only the latest release is fixed.

## What counts

- Reaching the board, a terminal or the composer without signing in, or from an origin or proxy
  that the configuration does not allow.
- Making Rubban answer a permission prompt, send text to a session or run a command that the
  signed-in user did not ask for.
- Reading another user's data, a session's content or a secret through the service.
- A release asset that does not match its `SHA256SUMS`.

## Known limits

These are accepted and written down, so they are not new reports:

- A message sent from the board can, rarely, land on a permission dialog drawn in the same
  instant ([docs/decisions.md](docs/decisions.md), D-35).
- Anyone who can run commands as your user on the same computer can already read Rubban's files
  and processes. Rubban does not defend against that.
- The board is meant for your own network or a reverse proxy you run
  ([docs/reverse-proxy.md](docs/reverse-proxy.md)), not for the open internet.
