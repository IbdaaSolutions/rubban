from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from rubban import paths


def _locs(tmp: Path) -> paths.Locations:
    return paths.Locations(config=tmp / "cfg", state=tmp / "st", runtime=tmp / "rt")


def test_prepare_creates_private_dirs(tmp_path: Path) -> None:
    locs = paths.prepare(_locs(tmp_path))
    for d in (locs.config, locs.state, locs.runtime):
        assert stat.S_IMODE(d.stat().st_mode) == 0o700


def test_refuses_location_inside_member(tmp_path: Path) -> None:
    member = tmp_path / "member"
    member.mkdir()
    locs = paths.Locations(config=member / "cfg", state=tmp_path / "st", runtime=tmp_path / "rt")
    with pytest.raises(paths.UnsafeLocationError) as exc:
        paths.check_locations(locs, [member])
    assert exc.value.code == "location_inside_protected_tree"


def test_refuses_symlink_alias_into_member(tmp_path: Path) -> None:
    member = tmp_path / "member"
    (member / "inner").mkdir(parents=True)
    alias = tmp_path / "alias"
    alias.symlink_to(member / "inner")
    locs = paths.Locations(config=alias, state=tmp_path / "st", runtime=tmp_path / "rt")
    with pytest.raises(paths.UnsafeLocationError):
        paths.check_locations(locs, [member])


def test_refuses_location_inside_source_tree() -> None:
    src = paths.source_tree()
    assert src is not None
    locs = paths.Locations(config=src / "config", state=src / "state", runtime=src / "run")
    with pytest.raises(paths.UnsafeLocationError):
        paths.check_locations(locs)


def test_runtime_dir_symlink_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir(mode=0o700)
    link = tmp_path / "rt"
    link.symlink_to(target)
    with pytest.raises(paths.UnsafeLocationError) as exc:
        paths.ensure_private_dir(link)
    assert exc.value.code == "not_a_real_directory"


def test_loose_existing_dir_is_refused_not_rechmodded(tmp_path: Path) -> None:
    d = tmp_path / "loose"
    d.mkdir(mode=0o755)
    os.chmod(d, 0o755)
    with pytest.raises(paths.UnsafeLocationError) as exc:
        paths.ensure_private_dir(d)
    assert exc.value.code == "wrong_mode"
    assert stat.S_IMODE(d.stat().st_mode) == 0o755  # untouched


def test_private_file_is_owner_only(tmp_path: Path) -> None:
    f = tmp_path / "d" / "secret.key"
    paths.write_private_file(f, b"x")
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert f.read_bytes() == b"x"


def test_default_runtime_path_fits_unix_socket_limit() -> None:
    sock = paths._default_runtime() / "t-0123abcd.sock"  # pyright: ignore[reportPrivateUsage]
    assert len(str(sock).encode()) < 100  # macOS AF_UNIX limit is 104 (research E18)


def test_private_file_never_follows_planted_tmp_symlink(tmp_path: Path) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me")
    d = tmp_path / "d"
    d.mkdir(mode=0o700)
    (d / ".secret.key.tmp").symlink_to(victim)  # the old predictable temp name
    paths.write_private_file(d / "secret.key", b"new")
    assert victim.read_text() == "keep me"


def test_world_writable_non_sticky_parent_refused(tmp_path: Path) -> None:
    loose = tmp_path / "loose"
    loose.mkdir()
    os.chmod(loose, 0o777)
    with pytest.raises(paths.UnsafeLocationError) as exc:
        paths.ensure_private_dir(loose / "rt")
    assert exc.value.code == "unsafe_parent"


def test_numeric_window_names_rejected() -> None:
    from rubban.config import models as cfg

    with pytest.raises(ValueError):
        cfg.StartCommand(name="2", command="x")


def test_missing_parents_are_created_private(tmp_path: Path) -> None:
    deep = tmp_path / "a" / "b" / "c"
    paths.ensure_private_dir(deep)
    for d in (tmp_path / "a", tmp_path / "a" / "b", deep):
        assert stat.S_IMODE(d.stat().st_mode) == 0o700


def test_saving_into_fresh_config_dir_then_reusing_it(tmp_path: Path) -> None:
    """Regression: the first save made <config> with the default mode; the next run refused it."""
    cfg_dir = tmp_path / "fresh-config"
    paths.write_private_file(cfg_dir / "workspaces" / "demo.toml", b"x")
    paths.ensure_private_dir(cfg_dir)  # must not raise wrong_mode


def test_attachments_live_owner_only_under_state(tmp_path: Path) -> None:
    """006 R6: ``<state>/attachments/<conversation>/<id>.<ext>``, folders 0700, files 0600."""
    locs = paths.prepare(_locs(tmp_path))
    assert locs.attachments == locs.state / "attachments"
    image = locs.attachments / "c1" / "a1.png"
    paths.write_private_file(image, b"\x89PNG")
    for d in (locs.attachments, image.parent):
        assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert stat.S_IMODE(image.stat().st_mode) == 0o600
