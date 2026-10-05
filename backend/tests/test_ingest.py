"""Source import (ingestion) tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from shorts_factory.db.repos import (
    ArtifactRepository,
    ProjectRepository,
    SourceVideoRepository,
)
from shorts_factory.media.hashing import sha256_file
from shorts_factory.media.ingest import (
    DuplicateSourceError,
    SourceImportError,
    SourceIngestor,
    SourceNotFoundError,
    UnsupportedFormatError,
)


@pytest.fixture
def repos(db):
    return SourceVideoRepository(db), ArtifactRepository(db)


@pytest.fixture
def ingestor(repos, storage, settings):
    sv, ar = repos
    return SourceIngestor(sv, ar, storage, settings)


def test_import_copies_and_deduplicates(
    ingestor, repos, storage, small_video, db
) -> None:
    """Import once: file copied, source + artifact created.
    Re-import same file: DuplicateSourceError raised, not a silent second copy."""
    sv, ar = repos
    proj = ProjectRepository(db).create("test-ingest-proj", storage_path="")

    result = ingestor.import_source(proj.id, str(small_video))
    assert result.source.sha256 is not None
    assert (Path(result.source.storage_path)).is_file()
    assert Path(result.source.storage_path).stat().st_size > 0

    # Dedupe by content
    with pytest.raises(DuplicateSourceError):
        ingestor.import_source(proj.id, str(small_video))

    # Only one source row exists
    assert len(sv.list_for_project(proj.id)) == 1

    # Source artifact is registered
    arts = ar.list_for_source(result.source.id)
    assert len(arts) == 1
    assert arts[0].kind == "source-media"
    assert arts[0].checksum_sha256 == result.source.sha256


def test_import_missing_file_raises(ingestor) -> None:
    with pytest.raises(SourceNotFoundError):
        ingestor.import_source("any-proj", "/this/path/does/not/exist.mp4")


def test_import_unsupported_extension_raises(ingestor, repos, tmp_path) -> None:
    bad = tmp_path / "document.pdf"
    bad.write_bytes(b"PDF-1.4 fake content here")
    with pytest.raises(UnsupportedFormatError) as exc_info:
        ingestor.import_source("any-proj", str(bad))
    assert ".pdf" in str(exc_info.value)


def test_import_path_with_dotdot_stays_inside_storage(
    ingestor, storage, tmp_path, db
) -> None:
    """A caller path containing ../ cannot redirect the stored copy outside
    the media root: storage location is derived only from generated IDs."""
    evil = (tmp_path / "sub" / "..").resolve() / "escape.mp4"
    evil.write_bytes(b"b" * 1024)

    proj = ProjectRepository(db).create("traversal-test", storage_path="")
    result = ingestor.import_source(proj.id, str(evil))
    stored = Path(result.source.storage_path)

    assert str(stored).startswith(str(storage.media_root))
    assert sha256_file(stored) == sha256_file(evil)
    # original filename kept as metadata only — no directory components
    assert result.source.filename == "escape.mp4"


def test_import_verifies_copy_integrity(
    ingestor, repos, tmp_path, db, monkeypatch
) -> None:
    """If the on-disk copy doesn't verify against the original SHA, the import
    fails and the rolled-back row is cleaned up."""
    proj = ProjectRepository(db).create("integrity-test", storage_path="")
    orig = tmp_path / "orig.mp4"
    orig.write_bytes(b"X" * 8192)

    # Sabotage the byte copy: the copy hash will not match the original hash.

    def bad_copy(src, dst, **kw):
        Path(dst).write_bytes(b"SABOTAGED")
    monkeypatch.setattr("shorts_factory.media.ingest.shutil.copy2", bad_copy)

    with pytest.raises(SourceImportError, match="verification failed"):
        ingestor.import_source(proj.id, str(orig))

    # rolled back: no source rows remain, no tmp leftovers
    assert ProjectRepository(db).get(proj.id) is not None
    assert len(repos[0].list_for_project(proj.id)) == 0


def test_import_creates_artifact_with_checksum(
    ingestor, repos, db, small_video
) -> None:
    sv, ar = repos
    proj = ProjectRepository(db).create("artifact-check", storage_path="")

    result = ingestor.import_source(proj.id, str(small_video))
    arts = ar.list_for_source(result.source.id)
    assert len(arts) == 1
    assert arts[0].checksum_sha256 == result.source.sha256
    assert arts[0].size_bytes == Path(result.source.storage_path).stat().st_size
    assert arts[0].source_id == result.source.id
