# Releasing

(Added by the 015 branch. Design: [specs/015-desktop-local-server/research.md](../specs/015-desktop-local-server/research.md).)

Releases are automated with [release-please](https://github.com/googleapis/release-please).
You write [Conventional Commits](https://www.conventionalcommits.org/); the tooling picks the
version, writes `CHANGELOG.md`, builds the desktop apps (the Python app for macOS and Linux, the Rust port for macOS) and
publishes them.

Files: `.github/workflows/ci.yml`, `.github/workflows/release.yml`, `release-please-config.json`,
`.release-please-manifest.json` (the current version).

## How a release happens

1. **Every merge to `main`** runs CI (`ci.yml`: secret and private-data scans, locale parity,
   lint, types, board build, tests, on Linux; the Rust port's tests and app bundle, on macOS) and
   `release.yml`. release-please then opens, or
   updates, **one release pull request** titled like "chore(main): release 0.2.0". It holds the
   next version, worked out from the commits since the last release, and the `CHANGELOG.md`
   entries.
2. **Merging that pull request** is the release. release-please tags `v0.2.0` and creates a
   **draft** GitHub release. The macOS app (Apple silicon), the Linux `.deb` and the Rust
   port's macOS app (`Rubban-Rust-<version>-macos-arm64.zip`, D-44) are built from that tag. Only
   when all three builds pass are they attached, with `SHA256SUMS`, and the release
   published. A failure leaves a draft, never a partial release.
3. Nothing else is needed. The release pull request edits only version numbers
   (`pyproject.toml` through the Python release type, `board/package.json`,
   `board/package-lock.json`, `rust/Cargo.toml`, the workspace crates in `rust/Cargo.lock`) and
   the changelog, in one commit, so it needs no review of code. `uv.lock` keeps the
   old version of Rubban itself until the next `uv lock` (MEASURED on the first run: release-please's
   TOML updater changes nothing there); builds use `--frozen`, so this does not affect them.

The `rust/Cargo.lock` entries are listed one per crate in `release-please-config.json`; a crate
added or renamed needs its entry there too. A missing entry only logs a warning in the release
job, but CI on the release pull request (`cargo test --workspace --locked`) then fails, before
anything is tagged. The Rust app is built with `--locked`, so a release tagged with a stale lock
fails its build and stays a draft. To recover: run `cd rust && cargo update --workspace` on
`main`, commit it, build the apps from `main` and attach them by hand (below).

Opened with the repository's default token, the release pull request's CI waits for a maintainer
to approve it in the Actions tab. With a repository secret **RELEASE_PLEASE_TOKEN** (a
fine-grained personal access token for this repository with Contents and Pull requests set to
read and write) it starts on its own; the workflow uses that secret when it exists.

## The first release

(Kept as a record: 0.1.0 was released this way.) Before the first tag,
`.release-please-manifest.json` said 0.1.0 (the version in
`pyproject.toml`), so without help the first proposal would be 0.1.1. Put this footer in the
message of the commit that brings this work to `main` (a squash merge's message, for example),
once:

```text
Release-As: 0.1.0
```

release-please then proposes 0.1.0 as the first release, with its `CHANGELOG.md` entry written
from the commits. The footer belongs to that one commit, so nothing has to be removed afterwards:
later releases follow the commit types below. (INFERRED from release-please's documentation of
the `Release-As` footer; not yet run on this repository.)

## Commit types and the version

Pre-1.0 (`bump-minor-pre-major` and `bump-patch-for-minor-pre-major` are both `true` in
`release-please-config.json`):

| Commit | Bump | Changelog section |
|--------|------|-------------------|
| `feat!:` or a `BREAKING CHANGE:` footer | minor (0.2.0 → 0.3.0) | with its type |
| `feat:` | patch (0.2.0 → 0.2.1) | Features |
| `fix:` | patch | Bug fixes |
| `perf:`, `revert:`, `docs:` | patch (only if nothing larger) | Performance, Reverts, Documentation |
| `refactor:`, `test:`, `build:`, `ci:`, `chore:` | no release on their own | hidden |

After 1.0 the usual rules apply: breaking → major, `feat` → minor, `fix` → patch. Write the
commit's first line for the changelog reader: it becomes the entry.

## Signing the macOS apps

Both macOS apps in a release are signed with a Developer ID and notarised by Apple (D-45), so a
downloaded copy opens with a double-click. `scripts/macos-sign.sh <app> <zip>` does it after the
build: it signs every program and library inside the app (hardened runtime, no entitlements),
then the app, sends the zip to Apple, staples the ticket and writes the zip again. A release
whose signing or notarisation fails stays a draft.

The workflow reads five secrets of the **release** environment (Settings → Environments →
release), which only the `main` branch may use, so a workflow pushed on any other branch cannot
reach them. No identity, team or key identifier is written in this repository.

| Secret | Holds |
|---|---|
| `MACOS_CERT_P12` | base64 of a `.p12` with one "Developer ID Application" certificate and its private key |
| `MACOS_CERT_PASSWORD` | that file's password |
| `NOTARY_KEY` | the text of an App Store Connect API key (`.p8`, Developer role is enough) |
| `NOTARY_KEY_ID`, `NOTARY_ISSUER_ID` | that key's ID and the account's issuer ID |

- **Renewing.** The certificate lasts five years. Make a new one, export it and set the two
  `MACOS_CERT_*` secrets again; apps already released keep working until their certificate ends.
- **A leaked API key**: revoke it in App Store Connect and set a new one. Nothing released is
  affected.
- **A leaked certificate and password**: revoke the certificate. macOS then refuses every app
  signed with it, so sign and publish the current release again.
- **A fork** has no secrets, so its release job fails at this step: set your own, or remove the
  step and publish ad hoc signed apps.
- **By hand**, with the certificate in your keychain and a profile saved once with
  `xcrun notarytool store-credentials`:
  `RUBBAN_SIGN_ID=<identity> RUBBAN_NOTARY_PROFILE=<profile> scripts/macos-sign.sh <app> <zip>`.

## One-time repository setting

On GitHub: Settings → Actions → General → Workflow permissions → tick **Allow GitHub Actions to
create and approve pull requests**. Without it release-please cannot open the release pull
request.

Optional: a repository secret **PRIVATE_DENYLIST** (Settings → Secrets and variables → Actions),
one private name per line, the same list as your local `<config>/private-denylist.txt`. CI's
private-data scan then flags those names too; without the secret it scans patterns only.

## Cost of Actions minutes

A public repository runs these workflows on GitHub's standard runners at no charge. The numbers
below matter only for a private copy or fork. (GUESSED from GitHub's published pricing for private
repositories; check your own plan's page before relying on it.)

- The free plan includes 2,000 Linux-minute equivalents a month. macOS minutes count about ten
  times as much.
- CI costs Linux minutes on each pull request and merge, and macOS minutes for the Rust port's
  job. The release pull request runs none.
- A release makes two macOS builds (the Python app and the Rust port), about 10 minutes each,
  roughly 100 Linux-minute equivalents apiece.
  The Linux build is a few minutes.
- Build artifacts are kept 1 day (`retention-days: 1`). Release assets do not count toward the
  500 MB artifact storage.

## File names are a contract

The desktop apps' [update check](desktop.md#updates) finds its download by exact name:
`Rubban-<v>-macos-arm64.zip`, `Rubban-Rust-<v>-macos-arm64.zip` and `rubban_<v>_amd64.deb`
(`<v>` is the tag without the `v`), and it checks them against `SHA256SUMS`. A release missing an
app's file or `SHA256SUMS` is not offered to that app. Renaming any of these breaks updates, so
change the apps' code first.

**Recommended:** turn on GitHub's immutable releases for the repository (Settings → General).
Both checksums come from the same release, so someone who could replace a file could replace its
checksum too. Immutable releases stop a published release's files from being changed. It does not
affect the workflow above, because files are attached while the release is still a draft.
(MEASURED 2026-12-02: v0.1.5 has `immutable: false`.)

## Making a release by hand

If the automation is down, build on each platform (`uv run python scripts/desktop/build.py`,
output in `dist/`; the Rust port: `cd rust && scripts/build-board.sh && scripts/make-app.sh`,
output in `rust/target/dist/`, renamed to `Rubban-Rust-<version>-macos-arm64.zip`), then:

```bash
cd dist && shasum -a 256 -- Rubban-*.zip rubban_*.deb > SHA256SUMS     # after copying the files here
gh release create v0.2.0 --draft --title v0.2.0 --notes-file ../notes.md ./*
gh release edit v0.2.0 --draft=false
```

The version in the file names must match the tag. Update `.release-please-manifest.json` and
`CHANGELOG.md` to the same version, or release-please will propose it again.
