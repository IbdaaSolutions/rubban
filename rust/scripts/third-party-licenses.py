#!/usr/bin/env python3
"""Write the licence texts of every crate the app is built from, to standard output.

The app is one compiled program, so the notices that MIT, Apache-2.0, BSD and the others ask to
travel with a copy cannot sit beside each library as they do in the Python app. make-app.sh puts
this file in the bundle as Resources/THIRD-PARTY-LICENSES.txt.

Crates and versions come from `cargo metadata --locked` for the platform being built; the texts
are the licence files inside each crate's own source package. A crate with no such file is listed
with its licence expression and where its source is. No path from this machine is written.

Exit code 1 if cargo cannot list the crates, or if a crate outside NO_LICENCE_FILE has no
licence file, so a build never ships an empty or thinned-out file.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

RUST_DIR = Path(__file__).resolve().parent.parent
LICENCE_FILE = re.compile(r"^(licen[cs]e|copying|notice|unlicense|copyright)", re.IGNORECASE)
RULE = "=" * 78
# Crates whose packages hold no licence file (the objc2 project keeps them at its repository's
# root). Any other crate without one fails the build: a missing text must be a decision.
NO_LICENCE_FILE = {
    "block2",
    "dispatch2",
    "objc2",
    "objc2-app-kit",
    "objc2-core-foundation",
    "objc2-core-graphics",
    "objc2-encode",
    "objc2-exception-helper",
    "objc2-foundation",
    "objc2-web-kit",
}


def host_triple() -> str:
    out = subprocess.run(["rustc", "-vV"], stdout=subprocess.PIPE, text=True, check=True).stdout
    for line in out.splitlines():
        if line.startswith("host: "):
            return line.removeprefix("host: ").strip()
    raise SystemExit("rustc did not name its host platform")


def crates() -> list[dict]:
    meta = json.loads(
        subprocess.run(
            [
                "cargo",
                "metadata",
                "--format-version",
                "1",
                "--locked",
                "--filter-platform",
                host_triple(),
            ],
            cwd=RUST_DIR,
            stdout=subprocess.PIPE,  # cargo's own errors go straight to the build log
            text=True,
            check=True,
        ).stdout
    )
    ours = set(meta["workspace_members"])
    nodes = {node["id"]: node for node in meta["resolve"]["nodes"]}
    # Follow normal and build dependencies from the workspace's crates; a crate reached only
    # through a dev-dependency is used by tests and is not in the app.
    used: set[str] = set()
    queue = list(ours)
    while queue:
        for dep in nodes[queue.pop()]["deps"]:
            compiled = any(kind["kind"] != "dev" for kind in dep["dep_kinds"])
            if compiled and dep["pkg"] not in used:
                used.add(dep["pkg"])
                queue.append(dep["pkg"])
    found = [p for p in meta["packages"] if p["id"] in used and p["id"] not in ours]
    return sorted(found, key=lambda p: (p["name"].lower(), p["version"]))


def licence_texts(package: dict) -> list[tuple[str, str]]:
    folder = Path(package["manifest_path"]).parent
    texts = []
    for path in sorted(folder.iterdir()):
        if path.is_file() and LICENCE_FILE.match(path.name):
            texts.append((path.name, path.read_text(encoding="utf-8", errors="replace").strip()))
    return texts


def main() -> int:
    packages = crates()
    if not packages:
        print("cargo listed no crates", file=sys.stderr)
        return 1
    out = [
        "Rubban (Rust port): third-party licences",
        "",
        f"This app is built from the {len(packages)} Rust crates below. Each entry gives the",
        "crate, its version, its licence and the licence files from its own source package.",
        "",
    ]
    without = []
    for package in packages:
        out += [
            RULE,
            f"{package['name']} {package['version']}",
            f"Licence: {package.get('license') or 'see below'}",
        ]
        if package.get("repository"):
            out.append(f"Source: {package['repository']}")
        out.append(RULE)
        texts = licence_texts(package)
        if not texts:
            without.append(package["name"])
            out += [
                "",
                "This crate's package holds no licence file; its licence is the one named above.",
                "",
            ]
        for name, text in texts:
            out += ["", f"--- {name} ---", "", text, ""]
    unexpected = sorted(set(without) - NO_LICENCE_FILE)
    if unexpected:
        print(f"no licence file in: {', '.join(unexpected)}", file=sys.stderr)
        return 1
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
