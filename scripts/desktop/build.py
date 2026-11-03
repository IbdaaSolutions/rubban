"""Build the Rubban desktop app for this platform (015 research D2, D3, D14 8-9).

    uv run python scripts/desktop/build.py [--skip-board]

macOS (Apple silicon): ``dist/Rubban-<version>-macos-arm64.zip`` holding ``Rubban.app``.
Linux: ``dist/rubban_<version>_<arch>.deb``.

Each bundle carries a standalone CPython (the one ``uv python install`` provides) with Rubban,
its board and the ``desktop`` extra installed into it. Nothing is downloaded at run time.
Console scripts are rewritten to find the bundled interpreter relative to themselves, so the
bundle works wherever it is moved. Run on the target OS: a bundled interpreter cannot be
cross-built.
"""

from __future__ import annotations

import argparse
import os
import platform
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BUILD = ROOT / "build" / "desktop"
DIST = ROOT / "dist"
# What must never appear in a published app: the checkout, and this machine's home. On a CI runner
# the home is not private and upstream wheels built on such runners already name it
# (pydantic_core's SBOM, the standalone Python's sysconfig), so only the checkout counts there.
PRIVATE_MARKS = (str(ROOT).encode(),) if os.environ.get("GITHUB_ACTIONS") else (
    str(ROOT).encode(), str(Path.home()).encode())  # fmt: skip
PYTHON = "3.14"
BUNDLE_ID = "io.github.rubban.desktop"  # autostart.APP_BUNDLE_ID
# Parts of the standard library a bundled Rubban never uses (size only).
DROP = ("test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3")

# A console script that runs the ``python3`` next to it, wherever the bundle is (the trick pip
# documents for relocatable scripts: sh runs line 2, Python reads lines 2-3 as a string).
RELOCATABLE = (
    '#!/bin/sh\n\'\'\'exec\' "$(dirname -- "$(realpath -- "$0")")/python3" "$0" "$@"\n\' \'\'\'\n'
)


def run(*argv: str | Path, cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    print("+", " ".join(str(a) for a in argv), flush=True)
    subprocess.run([str(a) for a in argv], cwd=cwd, check=True, env=env)


def version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]


def build_board() -> None:
    run("npm", "ci", "--no-audit", "--no-fund", cwd=ROOT / "board")
    run("npm", "run", "build", cwd=ROOT / "board")


def build_wheel() -> Path:
    out = BUILD / "wheel"
    shutil.rmtree(out, ignore_errors=True)
    run("uv", "build", "--wheel", "--out-dir", out, cwd=ROOT)
    (wheel,) = out.glob("rubban-*.whl")
    if not any(True for _ in (ROOT / "src/rubban/service/static").glob("index.html")):
        sys.exit("the board is not built (src/rubban/service/static/index.html missing)")
    return wheel


def standalone_python(dest: Path) -> Path:
    """A fresh copy of the standalone CPython into ``dest``; its ``bin/python3``."""
    store = BUILD / "pythons"
    run("uv", "python", "install", PYTHON, "--install-dir", store, "--no-bin")
    candidates = sorted(p for p in store.iterdir() if p.is_dir() and p.name.startswith("cpython-"))
    if not candidates:
        sys.exit("uv installed no standalone CPython")
    shutil.copytree(candidates[-1], dest, symlinks=True)
    lib = next((dest / "lib").glob("python3.*"))
    for name in DROP:
        shutil.rmtree(lib / name, ignore_errors=True)
    (lib / "EXTERNALLY-MANAGED").unlink(missing_ok=True)  # ours to install into
    return dest / "bin" / "python3"


def install(python: Path, wheel: Path) -> None:
    # Every dependency at the version uv.lock records (the licences in docs/dependencies.md are
    # read from those), then Rubban itself without resolving anything again.
    pinned = BUILD / "requirements.txt"
    run("uv", "export", "--frozen", "--no-dev", "--extra", "desktop", "--no-emit-project",
        "--no-header", "-o", pinned, cwd=ROOT)  # fmt: skip
    run("uv", "pip", "install", "--python", python, "--no-cache", "--require-hashes", "-r", pinned)
    run("uv", "pip", "install", "--python", python, "--no-cache", "--no-deps", wheel)
    bindir = python.parent
    for script in bindir.iterdir():
        if script.is_symlink() or not script.is_file():
            continue
        head = script.read_bytes()[:512]
        if head.startswith(b"#!/bin/sh\n'''exec' "):  # uv's own stub, with an absolute path
            body = script.read_text().split("\n", 3)[3]
        elif head.startswith(b"#!") and b"python" in head.split(b"\n", 1)[0]:
            body = script.read_text().split("\n", 1)[1]
        else:
            continue
        script.write_text(RELOCATABLE + body)
    home = python.parents[1]
    for tests in home.glob("lib/python*/site-packages/PyObjCTest"):
        shutil.rmtree(tests)  # PyObjC's own test suite, with debug symbols (size only)
    # Constitution X: nothing in a published app may name the machine it was built on. The
    # installer records the wheel's path; uv records where it unpacked the interpreter.
    for record in home.glob("lib/python*/site-packages/*.dist-info/direct_url.json"):
        record.unlink()
    store = re.compile(re.escape(str(BUILD / "pythons")) + r"/[^/'\" ]+")
    for data in home.glob("lib/python*/_sysconfig*"):
        data.write_text(store.sub("/install", data.read_text()))
    # Compiled once here, so a signed app never writes into itself (unchecked-hash: Python
    # does not compare them with the sources again). Paths inside them are made relative.
    for cache in home.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    # -B: the interpreter caches nothing of its own imports; -f: every file compiled afresh.
    run(python, "-I", "-B", "-m", "compileall", "-q", "-f", "-j", "0", "--invalidation-mode",
        "unchecked-hash", "-s", home, "-p", "/", home / "lib")  # fmt: skip


def check_clean(root: Path) -> None:
    """Fail the build if any file to be published names this machine (Constitution X)."""
    leaks = [str(p) for p in root.rglob("*") if p.is_file() and not p.is_symlink()
             and any(m in p.read_bytes() for m in PRIVATE_MARKS)]  # fmt: skip
    if leaks:
        sys.exit("the build names this machine in:\n" + "\n".join(leaks))


def launcher(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    head = "#!/bin/sh\n# Rubban launcher: runs the interpreter bundled beside it.\n"
    path.write_text(head + body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def icon_png(python: Path, path: Path, size: int, inset: float = 0.0) -> None:
    """Drawn by the bundled interpreter, which has Pillow (the build's own may not)."""
    code = (
        "import sys; from rubban.desktop.icon import draw; "
        "draw(int(sys.argv[1]), inset=float(sys.argv[3])).save(sys.argv[2])"
    )
    run(python, "-I", "-B", "-c", code, str(size), path, str(inset))


# --- macOS ---------------------------------------------------------------------------------------


def native_launcher(python: Path, out: Path) -> None:
    """The app's executable: a small program running the bundled Python in its own process, so
    macOS names the app Rubban, not python3 (launcher_macos.c). libpython gets a relocatable
    install name first; the standalone build records the absolute path it was unpacked at."""
    home = python.parents[1]
    lib = home / "lib" / f"libpython{PYTHON}.dylib"
    run("install_name_tool", "-id", f"@rpath/{lib.name}", lib)
    out.parent.mkdir(parents=True, exist_ok=True)
    run("xcrun", "clang", "-O2", "-mmacosx-version-min=14.0", "-o", out,
        HERE / "launcher_macos.c", f"-I{home / 'include' / f'python{PYTHON}'}",
        f"-L{lib.parent}", f"-lpython{PYTHON}",
        "-Wl,-rpath,@executable_path/../Resources/python/lib")  # fmt: skip


def build_macos(wheel: Path, ver: str) -> Path:
    app = BUILD / "Rubban.app"
    shutil.rmtree(app, ignore_errors=True)
    contents = app / "Contents"
    res = contents / "Resources"
    res.mkdir(parents=True)
    python = standalone_python(res / "python")
    install(python, wheel)
    native_launcher(python, contents / "MacOS" / "Rubban")
    launcher(res / "bin" / "rub",
             'here="$(dirname -- "$(realpath -- "$0")")"\n'
             'export PYTHONNOUSERSITE=1  # the app runs what it ships, never ~/.local\n'
             'exec "$here/../python/bin/python3" -P -m rubban.cli "$@"\n')  # fmt: skip
    iconset = BUILD / "Rubban.iconset"
    shutil.rmtree(iconset, ignore_errors=True)
    iconset.mkdir()
    for size in (16, 32, 128, 256, 512):
        # macOS app icons sit inside a margin of about a tenth of each side (Apple's grid).
        icon_png(python, iconset / f"icon_{size}x{size}.png", size, 0.1)
        icon_png(python, iconset / f"icon_{size}x{size}@2x.png", size * 2, 0.1)
    run("iconutil", "-c", "icns", iconset, "-o", res / "Rubban.icns")
    info = {
        "CFBundleName": "Rubban",
        "CFBundleDisplayName": "Rubban",
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleVersion": ver,
        "CFBundleShortVersionString": ver,
        "CFBundleExecutable": "Rubban",
        "CFBundleIconFile": "Rubban",
        "CFBundlePackageType": "APPL",
        "LSMinimumSystemVersion": "14.0",
        "NSHighResolutionCapable": True,
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    # Ad-hoc signature, every nested binary included; then a strict check (D14 9).
    check_clean(app)
    run("codesign", "--force", "--deep", "--sign", "-", app)
    run("codesign", "--verify", "--deep", "--strict", app)
    DIST.mkdir(exist_ok=True)
    out = DIST / f"Rubban-{ver}-macos-{platform.machine()}.zip"
    out.unlink(missing_ok=True)
    run("ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", app, out)
    return out


# --- Linux ---------------------------------------------------------------------------------------


def build_linux(wheel: Path, ver: str) -> Path:
    arch = {"x86_64": "amd64", "aarch64": "arm64"}.get(platform.machine(), platform.machine())
    root = BUILD / "deb"
    shutil.rmtree(root, ignore_errors=True)
    opt = root / "opt" / "rubban"
    python = standalone_python(opt / "python")
    install(python, wheel)
    launcher(opt / "bin" / "rub",
             'here="$(dirname -- "$(realpath -- "$0")")"\n'
             'export PYTHONNOUSERSITE=1  # the app runs what it ships, never ~/.local\n'
             'exec "$here/../python/bin/python3" -P -m rubban.cli "$@"\n')  # fmt: skip
    launcher(opt / "bin" / "rubban-desktop",
             'here="$(dirname -- "$(realpath -- "$0")")"\n'
             'export RUBBAN_APP_LAUNCHER=/usr/bin/rubban-desktop\n'
             'export PYTHONNOUSERSITE=1  # the app runs what it ships, never ~/.local\n'
             'exec "$here/../python/bin/python3" -P -m rubban.desktop "$@"\n')  # fmt: skip
    usr_bin = root / "usr" / "bin"
    usr_bin.mkdir(parents=True)
    for name in ("rub", "rubban-desktop"):
        (usr_bin / name).symlink_to(f"../../opt/rubban/bin/{name}")
    apps = root / "usr/share/applications"
    apps.mkdir(parents=True)
    (apps / "rubban.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Rubban\nExec=/usr/bin/rubban-desktop\n"
        "Icon=rubban\nCategories=Development;\nTerminal=false\n"
    )
    icons = root / "usr/share/icons/hicolor/256x256/apps"
    icons.mkdir(parents=True)
    icon_png(python, icons / "rubban.png", 256)
    size_kb = sum(f.stat().st_size for f in root.rglob("*") if f.is_file()) // 1024
    debian = root / "DEBIAN"
    debian.mkdir()
    (debian / "control").write_text(
        f"Package: rubban\nVersion: {ver}\nArchitecture: {arch}\nMaintainer: Rubban\n"
        f"Installed-Size: {size_kb}\nDepends: tmux (>= 3.6)\nRecommends: xdg-utils\n"
        "Section: devel\nPriority: optional\n"
        "Description: Coordinate several Claude Code sessions from a live board\n"
        " The Rubban CLI, its local board service and a tray app.\n"
    )
    DIST.mkdir(exist_ok=True)
    out = DIST / f"rubban_{ver}_{arch}.deb"
    check_clean(root)
    run("dpkg-deb", "--build", "--root-owner-group", root, out)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-board", action="store_true", help="use the board already built")
    args = ap.parse_args()
    os.chdir(ROOT)
    BUILD.mkdir(parents=True, exist_ok=True)
    if not args.skip_board:
        build_board()
    wheel = build_wheel()
    ver = version()
    if sys.platform == "darwin":
        out = build_macos(wheel, ver)
    elif sys.platform.startswith("linux"):
        out = build_linux(wheel, ver)
    else:
        sys.exit("the desktop app is built on macOS or Linux")
    print(out)


if __name__ == "__main__":
    main()
