from __future__ import annotations

import multiprocessing as mp
import os

import pytest

from rubban import paths
from rubban.launch import lock


def test_acquire_release_cycle(locs: paths.Locations) -> None:
    lock.acquire(locs, "demo")
    assert lock.holder(locs) == "demo"
    lock.acquire(locs, "demo")  # idempotent for the same workspace
    with pytest.raises(lock.WorkspaceLockedError) as exc:
        lock.acquire(locs, "other")
    assert exc.value.holder == "demo"
    lock.release(locs, "other")  # releasing someone else's lock does nothing
    assert lock.holder(locs) == "demo"
    lock.release(locs, "demo")
    assert lock.holder(locs) is None
    lock.acquire(locs, "other")


def _race(state: str, runtime: str, config: str, name: str, q: mp.Queue[str]) -> None:
    os.environ["RUBBAN_STATE_DIR"] = state
    loc = paths.Locations(
        config=paths.Path(config), state=paths.Path(state), runtime=paths.Path(runtime)
    )
    try:
        lock.acquire(loc, name)
        q.put(f"won:{name}")
    except lock.WorkspaceLockedError:
        q.put(f"lost:{name}")


def test_concurrent_acquire_one_winner(locs: paths.Locations) -> None:
    ctx = mp.get_context("spawn")
    q: mp.Queue[str] = ctx.Queue()
    procs = [
        ctx.Process(
            target=_race,
            args=(str(locs.state), str(locs.runtime), str(locs.config), f"ws{i}", q),
        )
        for i in range(4)
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(10)
    results = [q.get(timeout=5) for _ in procs]
    assert sum(r.startswith("won:") for r in results) == 1, results


def _hold_then_signal(state: str, name: str, q: mp.Queue[str], hold_s: float) -> None:
    import time

    st = paths.Path(state)
    loc = paths.Locations(config=st, state=st, runtime=st)
    try:
        with lock.hold(loc, name):
            q.put("held")
            time.sleep(hold_s)
    except lock.WorkspaceLockedError:
        q.put("refused")


def test_same_workspace_concurrent_start_is_refused(locs: paths.Locations) -> None:
    ctx = mp.get_context("spawn")
    q: mp.Queue[str] = ctx.Queue()
    first = ctx.Process(target=_hold_then_signal, args=(str(locs.state), "demo", q, 2.0))
    first.start()
    assert q.get(timeout=10) == "held"
    with pytest.raises(lock.WorkspaceLockedError), lock.hold(locs, "demo"):
        pass
    first.join(10)
