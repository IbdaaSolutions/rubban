"""Owner-only sockets, folders and files (Constitution VIII, research E18; task T027)."""

from __future__ import annotations

import asyncio
import stat

from rubban import paths
from rubban.launch import settings
from rubban.service.ingest import Ingest
from rubban.store import db


def mode(p: paths.Path) -> int:
    return stat.S_IMODE(p.lstat().st_mode)


def test_ingest_socket_and_runtime_dir_are_owner_only(locs: paths.Locations) -> None:
    async def go() -> None:
        server = await Ingest(db.connect(locs.database)).serve(locs.ingest_socket)
        try:
            assert stat.S_ISSOCK(locs.ingest_socket.lstat().st_mode)
            assert mode(locs.ingest_socket) == 0o600
            assert mode(locs.runtime) == 0o700
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(go())


def test_state_files_are_owner_only(locs: paths.Locations) -> None:
    db.connect(locs.database).close()
    target = settings.write(locs, workspace="demo", member="api", excludes=[], token="t0k")
    assert mode(locs.database) == 0o600
    assert mode(target) == 0o600
    for d in (locs.state, locs.config, target.parent):
        assert mode(d) == 0o700


def test_production_validators_reject_loose_modes(locs: paths.Locations) -> None:
    """Known-bad inputs go through the production checks, which must refuse them."""
    import pytest

    loose_dir = locs.state / "loose"
    loose_dir.mkdir(mode=0o755)
    loose_dir.chmod(0o755)
    with pytest.raises(paths.UnsafeLocationError):
        paths.ensure_private_dir(loose_dir)
    loose_db = locs.state / "loose.sqlite"
    loose_db.write_bytes(b"")
    loose_db.chmod(0o644)
    with pytest.raises(paths.UnsafeLocationError):
        db.connect(loose_db)
