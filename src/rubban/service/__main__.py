"""``python -m rubban.service --workspace NAME`` — the detached service entry point."""

from __future__ import annotations

import argparse
import logging

from rubban import paths
from rubban.config import models as cfg
from rubban.service.runner import AlreadyRunningError, run_foreground


def main() -> None:
    ap = argparse.ArgumentParser(prog="rubban.service")
    ap.add_argument("--workspace", required=True)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    locs = paths.resolve()
    ws = cfg.load_workspace(locs.workspaces / f"{args.workspace}.toml")
    paths.prepare(locs, ws.protected_roots())
    try:
        run_foreground(locs, ws.name)
    except AlreadyRunningError:
        logging.getLogger("rubban.service").info("another Rubban service is running; exiting")


if __name__ == "__main__":
    main()
