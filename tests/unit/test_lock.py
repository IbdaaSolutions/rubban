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
    lock.acquire(locs, "other")  # several projects may run at once (D-26)
    assert lock.running(locs) == ["demo", "other"]
    lock.release(locs, "other")
    assert lock.running(locs) == ["demo"]
    lock.release(locs, "nobody")  # releasing a project that is not running does nothing
    lock.release(locs, "demo")
    assert lock.holder(locs) is None and lock.running(locs) == []


def _race(state: str, runtime: str, config: str, name: str, q: mp.Queue[str]) -> None:
    os.environ["RUBBAN_STATE_DIR"] = state
    loc = paths.Locations(
        config=paths.Path(config), state=paths.Path(state), runtime=paths.Path(runtime)
    )
    try:
        with lock.hold(loc, name):
            import time

            time.sleep(0.5)
        q.put(f"won:{name}")
    except lock.WorkspaceLockedError:
        q.put(f"lost:{name}")


def _racers(locs: paths.Locations, names: list[str]) -> list[str]:
    ctx = mp.get_context("spawn")
    q: mp.Queue[str] = ctx.Queue()
    procs = [
        ctx.Process(target=_race, args=(str(locs.state), str(locs.runtime), str(locs.config), n, q))
        for n in names
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(10)
    return [q.get(timeout=5) for _ in procs]


def test_same_project_concurrent_holds_one_winner(locs: paths.Locations) -> None:
    results = _racers(locs, ["demo"] * 4)
    assert sum(r.startswith("won:") for r in results) == 1, results


def test_different_projects_never_block_each_other(locs: paths.Locations) -> None:
    results = _racers(locs, [f"ws{i}" for i in range(4)])
    assert all(r.startswith("won:") for r in results), results
    assert sorted(lock.running(locs)) == ["ws0", "ws1", "ws2", "ws3"]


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


def test_a_001_active_workspace_is_adopted_after_upgrade(locs: paths.Locations) -> None:
    paths.write_private_file(locs.state / "active.lock", b"demo")
    assert lock.running(locs) == ["demo"]
    assert not (locs.state / "active.lock").exists()


def _barrier_try(state: str, mode: str, q: mp.Queue[str]) -> None:
    """Another process's one attempt at the barrier (flock is per open file, so this is what a
    second process sees)."""
    loc = paths.Locations(
        config=paths.Path(state) / "c", state=paths.Path(state), runtime=paths.Path(state) / "r"
    )
    try:
        with lock.reset_barrier(loc, "shared" if mode == "shared" else "exclusive"):
            q.put("ok")
    except lock.ResettingError:
        q.put("resetting")
    except lock.BarrierBusyError:
        q.put("busy")


def _barrier_from_another_process(locs: paths.Locations, mode: str) -> str:
    ctx = mp.get_context("spawn")
    q: mp.Queue[str] = ctx.Queue()
    p = ctx.Process(target=_barrier_try, args=(str(locs.state), mode, q))
    p.start()
    p.join(30)
    return q.get(timeout=5)


def test_012_reset_barrier_shares_work_and_excludes_a_reset(locs: paths.Locations) -> None:
    """012 research R11: work holds it shared (many at once); a reset holds it exclusive, so new
    work is refused (503 ``resetting``) and a reset cannot begin while work runs."""
    with lock.reset_barrier(locs, "shared"):
        assert _barrier_from_another_process(locs, "shared") == "ok"
        assert _barrier_from_another_process(locs, "exclusive") == "busy"
    with lock.reset_barrier(locs, "exclusive"):
        assert _barrier_from_another_process(locs, "shared") == "resetting"
        assert _barrier_from_another_process(locs, "exclusive") == "busy"
    assert _barrier_from_another_process(locs, "exclusive") == "ok"
    assert (locs.state / "reset.lock").stat().st_mode & 0o077 == 0
