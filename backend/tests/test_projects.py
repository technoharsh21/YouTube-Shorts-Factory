"""Project/source-video/artifact repository tests."""

from __future__ import annotations

import pytest

from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    ArtifactRepository,
    ProjectRepository,
    SourceVideoRepository,
)


def test_project_create_and_get(db: Database) -> None:
    repo = ProjectRepository(db)
    proj = repo.create("My Show", storage_path="/srv/media/projects/abc")
    fetched = repo.get(proj.id)
    assert fetched is not None
    assert fetched.name == "My Show"
    assert fetched.status == "active"
    assert fetched.storage_path == "/srv/media/projects/abc"


def test_project_name_validated(db: Database) -> None:
    repo = ProjectRepository(db)
    with pytest.raises(ValueError):
        repo.create("", storage_path="")
    with pytest.raises(ValueError):
        repo.create("x" * 201, storage_path="")


def test_project_get_missing(db: Database) -> None:
    assert ProjectRepository(db).get("nope") is None


def test_project_list(db: Database) -> None:
    repo = ProjectRepository(db)
    repo.create("A", storage_path="")
    repo.create("B", storage_path="")
    names = {p.name for p in repo.list()}
    assert names == {"A", "B"}


def test_source_video_register(db: Database) -> None:
    proj = ProjectRepository(db).create("Show", storage_path="")
    src = SourceVideoRepository(db).register(
        proj.id, "ep1.mp4", "/media/ep1.mp4", {"duration": 100}
    )
    assert src.project_id == proj.id
    assert src.status == "registered"
    listed = SourceVideoRepository(db).list_for_project(proj.id)
    assert [s.id for s in listed] == [src.id]


def test_source_video_unknown_project(db: Database) -> None:
    with pytest.raises(ValueError):
        SourceVideoRepository(db).register("ghost", "x.mp4", "/x.mp4", {})


def test_artifact_record_and_list(db: Database) -> None:
    from shorts_factory.jobs.queue import JobQueue

    job = JobQueue(db).enqueue("test.echo", {})
    repo = ArtifactRepository(db)
    art = repo.record("render", "/media/renders/out.mp4", job_id=job.id, size_bytes=123)
    listed = repo.list_for_job(job.id)
    assert [a.id for a in listed] == [art.id]
    assert listed[0].kind == "render"
    assert listed[0].size_bytes == 123
