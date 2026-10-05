"""Source-video ingestion.

Import = validate path -> hash FULL file -> duplicate check -> atomic copy
into immutable project storage -> persist metadata + artifact row.
Video bytes never enter SQLite; the DB stores paths and the content hash.

Identity is the SHA-256 of the complete file, never the filename.
Existing sources are never silently overwritten (duplicates are reported;
filename collisions inside storage use unique generated names).
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings
from ..db.repos import ArtifactRepository, SourceVideoRepository
from ..logging_setup import get_logger
from ..models import SourceVideo
from ..storage.layout import StorageLayout
from .hashing import sha256_file

log = get_logger("media.ingest")

#: Files up to this size are copied synchronously during import.
_SYNC_IMPORT_WARN_BYTES = 2 * 1024**3  # 2 GiB


class SourceImportError(ValueError):
    """Base import failure with an HTTP-mappable kind."""

    kind = "import_error"


class SourceNotFoundError(SourceImportError):
    kind = "not_found"

    def __init__(self) -> None:
        super().__init__("source file not found (or not a regular file)")


class UnsupportedFormatError(SourceImportError):
    kind = "unsupported_format"

    def __init__(self, ext: str) -> None:
        super().__init__(
            f"unsupported file extension {ext!r}; ffprobe validation follows "
            "import but the extension gate rejects obviously wrong inputs"
        )
        self.ext = ext


class DuplicateSourceError(SourceImportError):
    kind = "duplicate"

    def __init__(self, existing_source_id: str, existing_filename: str) -> None:
        super().__init__(
            f"duplicate content: identical SHA-256 already imported as "
            f"source {existing_source_id} ({existing_filename!r})"
        )
        self.existing_source_id = existing_source_id


@dataclass(frozen=True)
class ImportResult:
    source: SourceVideo
    artifact_id: str


def _safe_original_name(raw_path: Path) -> str:
    """Original filename kept as metadata only — directory components and any
    traversal are stripped so it can never influence storage paths."""
    name = raw_path.name.strip() or "source.bin"
    return name[:500]


class SourceIngestor:
    def __init__(
        self,
        sources: SourceVideoRepository,
        artifacts: ArtifactRepository,
        storage: StorageLayout,
        settings: Settings,
    ) -> None:
        self._sources = sources
        self._artifacts = artifacts
        self._storage = storage
        self._settings = settings

    def import_source(self, project_id: str, source_path: str) -> ImportResult:
        src_path = Path(source_path).expanduser()

        # 1. Path validation (no traversal possible: we only READ this path and
        # never derive storage locations from its components).
        if not src_path.is_file():
            raise SourceNotFoundError()

        # 2. Extension gate (cheap first check; ffprobe is the real gate).
        ext = src_path.suffix.lower()
        if ext not in self._settings.allowed_source_extensions:
            raise UnsupportedFormatError(ext)

        # 3. Full-file SHA-256 -> content identity.
        sha = sha256_file(src_path)

        # 4. Duplicate detection by content, not name.
        dup = self._sources.find_by_sha256(sha)
        if dup is not None:
            raise DuplicateSourceError(dup.id, dup.filename)

        # 5. Copy atomically into immutable project storage.
        original_name = _safe_original_name(src_path)
        source = self._sources.register(project_id, original_name, storage_path="")
        paths = self._storage.project_paths(project_id)
        paths.source.mkdir(parents=True, exist_ok=True)
        paths.tmp.mkdir(parents=True, exist_ok=True)

        stored_name = f"{source.id}{ext}"  # unique per source: no collisions
        final_path = paths.source / stored_name
        tmp_path = paths.tmp / f"{source.id}.importing"
        size = src_path.stat().st_size
        if size > _SYNC_IMPORT_WARN_BYTES:
            log.warning(
                "importing very large source synchronously",
                extra={"context": {"source": original_name, "size_bytes": size}},
            )
        try:
            # copy2 preserves timestamps; fsync keeps crash semantics honest.
            shutil.copy2(src_path, tmp_path)
            with tmp_path.open("rb") as fh:
                fh.flush()
                os.fsync(fh.fileno())
            # Verify the COPY byte-for-byte via hash before declaring success.
            copied_sha = sha256_file(tmp_path)
            if copied_sha != sha:
                raise SourceImportError(
                    "copy verification failed: hash mismatch after import"
                )
            os.replace(tmp_path, final_path)  # atomic within same fs
        except OSError as exc:
            tmp_path.unlink(missing_ok=True)
            self._sources.delete(source.id)
            raise SourceImportError(f"import failed: {exc}") from exc
        except SourceImportError:
            tmp_path.unlink(missing_ok=True)
            self._sources.delete(source.id)
            raise

        # 6. Persist metadata + register the immutable source artifact.
        updated = self._sources.finalize_import(
            source.id, sha256=sha, size_bytes=size, storage_path=str(final_path)
        )
        artifact = self._artifacts.record(
            kind="source-media",
            storage_path=str(final_path),
            project_id=project_id,
            source_id=source.id,
            checksum_sha256=sha,
            size_bytes=size,
        )
        log.info(
            "source imported",
            extra={"context": {"source_id": source.id, "project_id": project_id,
                               "filename": original_name, "sha256": sha[:12]}},
        )
        return ImportResult(source=updated, artifact_id=artifact.id)
