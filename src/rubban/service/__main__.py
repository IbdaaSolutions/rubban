"""``python -m rubban.service [--workspace NAME]`` — the detached service entry point.

With no workspace the service starts for the board alone, also when no project exists at all
(012 FR-002)."""

from __future__ import annotations

import argparse
import logging

from rubban import paths
from rubban.config import models as cfg
from rubban.service.runner import AlreadyRunningError, run_foreground


def main() -> None:
    ap = argparse.ArgumentParser(prog="rubban.service")
    ap.add_argument("--workspace", default=None)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    locs = paths.resolve()
    # One service per host, serving every project: Rubban's folders are checked against every
    # project's roots, whichever project it was started for (Constitution II).
    paths.prepare(locs, cfg.every_protected_root(locs, skip_unreadable=True))
    try:
        run_foreground(locs, args.workspace or None)
    except AlreadyRunningError:
        logging.getLogger("rubban.service").info("another Rubban service is running; exiting")


if __name__ == "__main__":
    main()
