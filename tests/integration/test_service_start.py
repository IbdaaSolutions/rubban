"""A service start is reported as started only once the board listens (akhiq T090 cycle 4 W3)."""

from __future__ import annotations

import socket
import tomllib
from pathlib import Path

from rubban import paths
from rubban.config import models as cfg
from rubban.service import runner


def test_a_service_that_cannot_listen_is_never_reported_as_running(
    locs: paths.Locations, tmp_path: Path
) -> None:
    (tmp_path / "ws" / "api").mkdir(parents=True)
    cfg.save_workspace(
        locs,
        cfg.Workspace.model_validate(
            {
                "name": "demo",
                "root": str(tmp_path / "ws"),
                "members": [{"name": "api", "path": str(tmp_path / "ws" / "api")}],
            }
        ),
    )
    port = tomllib.loads(locs.service_config.read_text())["listen"]["port"]
    with socket.socket() as held:  # something else already has the board's address
        held.bind(("127.0.0.1", port))
        held.listen(1)
        assert runner.start_detached(locs, "demo") is None
        assert runner.running_pid(locs) is None
    pid = runner.start_detached(locs, "demo")  # the address is free again
    try:
        assert pid is not None and runner.running_pid(locs) == pid
    finally:
        assert runner.stop(locs)
