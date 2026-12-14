# The desktop app

(Added by the 015 branch. Design and platform facts: [specs/015-desktop-local-server/](../specs/015-desktop-local-server/).)

Rubban's board is a local web server. On macOS the desktop app is a window showing the board, plus
a **menu-bar icon** that starts, stops and restarts that server and can start it for you when you
sign in. On Linux it is the tray icon, and the board opens in your browser. Quitting the app does
not stop the server, and stopping the server never stops your agents (they are ordinary tmux
sessions).

| Platform | Package | Tested on |
|----------|---------|-----------|
| macOS | `Rubban-<version>-macos-arm64.zip` (contains `Rubban.app`) | Apple silicon, macOS 27 (MEASURED: built, installed and driven) |
| Linux | `rubban_<version>_amd64.deb` | Ubuntu 26.04.1 in a container, x86-64 emulated; tray under Xvfb with a stand-in tray (MEASURED). A real Ubuntu desktop's tray: INFERRED, not yet measured |

Both are attached to each [release](releasing.md) with a `SHA256SUMS` file. Check the download
first:

```bash
shasum -a 256 -c SHA256SUMS --ignore-missing     # macOS (sha256sum -c on Linux)
```

You still need tmux ≥ 3.6 and Claude Code (signed in by you) to start agents, as for the command
line install. Neither is needed to start the board on macOS; the Linux `.deb` installs tmux as a
dependency. On Linux without `zenity`, the tray asks nothing before **Reset network settings**
or **Start server at login**: choosing the item is taken as the answer.

Windows is not supported: Rubban needs tmux and Unix sockets. A Windows computer can still open
the board in its browser when the board runs on a Mac or Linux machine you can reach.

## Install

### macOS

1. Unzip the download and move `Rubban.app` to Applications.
2. **First open.** Double-click it. Released apps are signed with the publisher's Developer ID
   and notarised by Apple, so macOS asks once whether to open an app downloaded from the internet
   and then opens it. An app you built yourself, and releases up to 0.1.6, are signed ad hoc
   instead: macOS blocks the double-click, and you open it once from System Settings → Privacy &
   Security → **Open Anyway**. Do not turn Gatekeeper off to get around it.
3. The Rubban window opens on the board, starting the server first if it was stopped. Sign in
   once; the window remembers it.
4. **Closing the window** (✕ or ⌘W) only hides it: the app keeps running in the Dock and the
   menu bar. Open the app again, or click its Dock icon, to bring the window back. **⌘Q** quits
   the app; the server keeps running.
5. The menu-bar icon (a ring around a diamond, filled while the server runs, hollow when it is
   stopped) has the rest of the commands. The same commands are in the app's own **Server** menu,
   and **Rubban → Server settings…** (⌘,) opens the board's Server settings page. Started at
   login, the app opens to the menu bar only.
6. **Only one copy runs.** Opening the app again brings its window forward.
7. **A server from another Rubban install** (for example `rub` installed with `uv tool`) is
   shown as such in the menu ("Server running from another Rubban install"). The app asks once
   whether to restart it with the app's own version; its board has no Server settings page
   until you do. Agents keep running either way.
8. The app takes your shell's `PATH` when it opens, so the server it starts finds tmux and
   Claude Code as a terminal would. If you change where those live, restart the server.

### Linux

```bash
sudo apt install ./rubban_<version>_amd64.deb
```

This installs `/opt/rubban` (the app with its own Python), `/usr/bin/rub` and
`/usr/bin/rubban-desktop`. Open **Rubban** from the application list, or run `rubban-desktop`.

### Updating (macOS)

Quit the app (⌘Q) and stop the server (**Server → Stop server**, or `rub down --board`) before
replacing `Rubban.app`: the server runs from inside the app, and macOS may refuse to replace
files in use, leaving a half-copied app. Then open the new app; it starts the server again. Your
agents keep running throughout. (MEASURED 2026-11-03 on this branch's own reinstall.)

## Updates

(Added by the 017 branch. Design and measurements: [specs/017-app-updates/](../specs/017-app-updates/).)

The desktop app can tell you when a new release is out and, in the Rust Mac app, install it. It is
off until you agree.

**What is sent.** One anonymous request to GitHub's releases API for
`github.com/IbdaaSolutions/rubban`, with the header `User-Agent: rubban`. Nothing else: no token,
and nothing about you, your computer or your workspace. Downloads come from the same release
page.

**When.** The app asks once, at first start, in its own window. Until you answer, nothing is
sent. Once checks are on, it checks when the app starts and then once a day.

**Where to change it.** **Server settings → Updates** on the board, or the app's menu →
**Updates**.

| Setting | Choices |
|---------|---------|
| Check automatically | On or off. Off sends nothing at all, and drops any update already found or downloaded. |
| When an update is found | **Tell me**; **download it**; or **download and install at next start**. |
| Channel | **Stable**, or **pre-release** (stable releases and pre-releases). |
| Check now | Checks at once. |
| Skip this version | Hides that one version; a newer one is still offered. Undo it on the board with **Stop skipping it**. |

**Who can do what.** Anyone signed in to the board sees that an update exists. Only users with
Server settings rights change the settings or install.

**Release notes.** **Release notes**, in the board's update notice or in Server settings, opens
the offered release's notes in an overlay, with **Open on GitHub** for its release page. The notes
arrive with the check itself, so nothing more is sent. They are shown as written: links to other
sites work, but no HTML runs and no image is loaded. Up to 32 KB is kept, and longer notes say
the rest is on the release page. (Added by the 018 branch: [specs/018-update-progress-notes/](../specs/018-update-progress-notes/).)

**Progress (Rust Mac app).** While an update downloads, Server settings shows a bar with the
percent and the size, then the step it is on: checking, unpacking, checking the signature,
putting it in place and restarting. The board's update notice and the menu's **Updates** item
show the percent too.

**What Install does (Rust Mac app).**

1. It downloads the file and checks it against `SHA256SUMS` and against the digest GitHub shows
   for it, then unpacks it beside the app and checks the bundle id, the version and the code
   signature. (Both checksums come from GitHub, so they catch a damaged download, not a
   compromised release. The signature is what shows the build is ours; an app that is only
   ad-hoc signed is shown as "checked, not signed".)
2. It swaps the app in place, starts the new one, and restarts the server. Agents keep running,
   because they live in tmux. (MEASURED 2026-12-02: with three agents running, replacing the app
   and restarting the server left the same sessions and processes.)
3. If the new app does not start within 60 seconds, the previous app is put back and the board
   says "rolled back".
4. A version that failed or rolled back is not tried again on its own; press Install to try it
   again.
5. If the app's folder cannot be written (an app only an administrator can change), there is no
   Install, only the release link.

**Python app.** It only tells you, and shows the next step:

- Mac `.app`: download the new zip from the release page.
- `.deb`: `sudo apt install ./rubban_<version>_amd64.deb`.
- A clone: update it, then `uv tool install --reinstall .`.

**`rub` alone never checks.** Only the desktop app does. A server started without the app shows
"Updates are managed by the desktop app".

**Files.** Settings live in `updates.toml` in the config folder (keys `check`, `when_found`,
`channel`, `skipped`), apart from `rubban.toml`. State lives in `updates.json` in the state
folder. Both survive an update.

## The menu

| Item | What it does |
|------|--------------|
| "Server running at …" / "Server stopped" | The first line: what is true now, never a guess. |
| **Start server** / **Stop server** / **Restart server** | Starts, stops or restarts the board's server. Agents are never stopped. |
| **Open board** | Shows the app window on the board (macOS), or opens the board in your browser (Linux). |
| **Server settings…** | Opens the board's owner-only [Server settings](#server-settings) page. |
| **Start server at login** | Turns on [start at login](#start-at-login). Shows the file and command first and asks. |
| **Open app at login** | Opens this app, too, when you sign in. |
| **Reset network settings** | Listen on this computer only, answer every connection and unblock all, then restart the server. Trusted proxies and the public address are kept. Use it if you lock yourself out. |
| **Open log folder** | Opens the folder with the service log. |
| **Quit Rubban (the server keeps running)** | Closes the icon only. |

## Server settings

The board's **Server settings** page (`/-/server`, owner only) edits what the menu cannot: which
address the board listens on, whether it answers every connection or only a reverse proxy, the
public address, whether proxies must use HTTPS, and a list of recent connections you can mark
**Trust** (as a proxy) or **Block**. The same settings are available as `rub server …` and live
in the `[access]` section of the settings file (`examples/rubban.example.toml`). For a proxy on
another machine, see [deploy/README.md](../deploy/README.md#a-reverse-proxy-on-another-machine).

## Start at login

**Start server at login** (or `rub autostart on`) writes one per-user file and starts the server
under it:

| Platform | File | Run by |
|----------|------|--------|
| macOS | `~/Library/LaunchAgents/rubban.server.plist` | a per-user LaunchAgent |
| Linux | `~/.config/systemd/user/rubban.service` | a systemd user unit |

It runs Rubban's own Python with `-m rubban.service` (the board alone, no shell and no profile):
no agent starts, and nothing runs as root. You see the
file and command and confirm before anything is written. If a server you started yourself with
`rub up` is running, it is stopped first, and your agents keep running.

- On Linux, `systemctl --user enable` also adds its usual link to the unit in
  `~/.config/systemd/user/default.target.wants/`; turning it off removes it again.
- **Turn it off:** untick **Start server at login** or run `rub autostart off`. That removes
  Rubban's file. A server that is running keeps running until you stop it. On macOS, a server
  that was started at login stays under launchd until you sign out, so until then a crash still
  restarts it; stop it (**Stop server**, `rub down --board`) if you want it gone now.
- **If it crashes**, the login job starts it again. **If you stop it on purpose** (**Stop
  server**, `rub down --board`), it stays stopped.
- **macOS gives up** after 5 crashes in 5 minutes, and the menu says "Server stopped: it crashed
  too often". Start it again from the menu or with `rub server restart`, and read the log.
- **Not before sign-in.** The job runs when you sign in, not at boot, because your Claude sign-in
  is only available then. Check with `rub autostart status [--json]`. If the app moved or was
  updated, the status says the file is stale: run `rub autostart on` again.
- `rub autostart app on|off` does the same for the app's own icon (**Open app at login**).

## The bundled `rub`

The app carries its own `rub`: `Rubban.app/Contents/Resources/bin/rub` on macOS, `/usr/bin/rub`
on Linux (the package puts it on your PATH). On macOS, put it on your PATH yourself with a
symlink:

```bash
mkdir -p ~/.local/bin
ln -s /Applications/Rubban.app/Contents/Resources/bin/rub ~/.local/bin/rub
```

(Add `~/.local/bin` to your PATH if it is not there.) If you also installed `rub` with
`uv tool install`, keep one of them on your PATH to avoid running the older of the two. Check
with `rub --version`.

## Linux tray

**The icon has no menu yet.** The `.deb` uses pystray's X11 tray, which shows an icon but no
menu (MEASURED from pystray 0.19.5: its X11 backend has no menus). Clicking the icon starts the
server if needed and opens the board in your browser; everything else the macOS menu offers is
on the board's Server settings page, or `rub server …` and `rub autostart …`. A menu needs a
GTK-based backend, which the bundled Python does not include yet.

The icon shows on desktops with a system tray (KDE, XFCE, Cinnamon, MATE). GNOME has none unless
you add a tray extension. Without one, the app opens the board instead and says: "No menu-bar or
tray icon can be shown here, so the board opens instead. Use rub server and rub autostart for the
rest." `rubban-desktop --no-tray` does the same on purpose.

**Before sign-in (linger).** A user unit normally stops when you sign out. To keep the server
running without being signed in, run `loginctl enable-linger` yourself. That is your own advanced
step: Rubban never does it, and your Claude sign-in may not be available to a session that
starts that way.

## Uninstall

1. Turn off start at login first, while `rub` still exists: `rub autostart off`
   (and `rub autostart app off` if you turned on **Open app at login**).
2. Stop the server if you want it stopped: `rub down --board`. Agents keep running unless you
   stop them (`rub down --all`).
3. macOS: quit the app and move `Rubban.app` to the Bin. Linux: `sudo apt remove rubban`.

Your settings and records stay in Rubban's config and state folders. `rub reset` (before you
uninstall) deletes them; see the [README](../README.md).
