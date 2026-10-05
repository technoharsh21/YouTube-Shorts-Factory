"""Storage layout tests: deterministic dirs, id safety, writability."""

from __future__ import annotations

import pytest

from shorts_factory.storage.layout import StorageLayout, validate_id


def test_project_layout_creates_all_subdirs(storage: StorageLayout) -> None:
    paths = storage.create_project_layout("proj123")
    for d in paths.all_dirs():
        assert d.is_dir(), d
    assert paths.root == storage.media_root / "projects" / "proj123"


def test_create_layout_idempotent(storage: StorageLayout) -> None:
    a = storage.create_project_layout("proj123")
    marker = a.scripts / "keep.txt"
    marker.write_text("x")
    b = storage.create_project_layout("proj123")
    assert marker.exists()
    assert a.root == b.root


def test_validate_id_rejects_traversal() -> None:
    bad = ["../evil", "a/b", "", "x" * 65, ".hidden", "-lead"]
    for value in bad:
        with pytest.raises(ValueError):
            validate_id(value)


def test_validate_id_accepts_normal_ids() -> None:
    for good in ("abc123", "a-b_c", "A1", "0"):
        assert validate_id(good) == good


def test_is_writable_true(storage: StorageLayout) -> None:
    assert storage.is_writable()


def test_is_writable_false_for_bad_root(tmp_path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    layout = StorageLayout(blocker / "media", blocker / "tmp")
    # temp_dir can't be created (ancestor is a file) -> not writable
    assert not layout.is_writable()


def test_job_tmp_dir_under_temp(storage: StorageLayout) -> None:
    d = storage.job_tmp_dir("job42")
    assert str(d).startswith(str(storage.temp_dir))
    with pytest.raises(ValueError):
        storage.job_tmp_dir("../escape")
