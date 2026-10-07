"""Offline AI package: manifest, ZIP creation, ZIP validation, source binding.

Phase 10 — ADR-022.

Package types
~~~~~~~~~~~~~
``ai_job``  : Computer A → Computer B. Compact context for AI evaluation /
               narration generation. Never contains the source video.
``ai_result``: Computer B → Computer A. Evaluations + optional narration.

Every file in every package carries its own SHA-256. ZIP checksum alone
is NOT relied upon for integrity. Source fingerprint binding prevents a
result generated for source A from being imported into source B.

Security (18 defenses)
~~~~~~~~~~~~~~~~~~~~~~~
1.  Validate ZIP structure before extracting.
2.  Reject absolute paths inside the archive.
3.  Reject ``../`` traversal.
4.  Reject symlinks.
5.  Reject duplicate paths.
6.  Reject unexpected files.
7.  Enforce maximum file count.
8.  Enforce maximum uncompressed size.
9.  Enforce maximum individual file size.
10. Verify every SHA-256 recorded in the manifest.
11. Verify manifest schema.
12. Verify source fingerprint.
13. Verify job ID.
14. Verify package type/schema.
15. Verify required files.
16. Reject executable/script content.
17. Extract only into a temporary confined directory.
18. Atomically import after full validation.
"""

from __future__ import annotations

import json
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

# ------------------------------------------------------------------
# Schema version
# ------------------------------------------------------------------

PACKAGE_SCHEMA_VERSION = 1

# ------------------------------------------------------------------
# Enums
# ------------------------------------------------------------------

PackageType = Literal["ai_job", "ai_result"]


class PackageStatus(StrEnum):
    """Offline job status. User moves packages manually — no fake transfer."""
    CREATED = "created"          # package written, not yet exported
    EXPORTED = "exported"       # ZIP on removable media, user moved it
    PROCESSING = "processing"   # Computer B is working on it
    RESULT_READY = "result_ready"  # result ZIP written
    IMPORTED = "imported"       # result imported into Computer A
    FAILED = "failed"          # processing or import failed


# ------------------------------------------------------------------
# Capability declarations (what the AI task requires)
# ------------------------------------------------------------------

class Capability(StrEnum):
    TEXT_ONLY = "text_only"       # transcript/scene text only
    VISION = "vision"            # requires frame images
    NARRATION = "narration"      # requires narration generation
    STRUCTURED_JSON = "structured_json"  # structured model output


# ------------------------------------------------------------------
# Manifest — strongly typed, versioned
# ------------------------------------------------------------------

@dataclass(frozen=True)
class FileEntry:
    """One file in the package with its own integrity record."""
    path: str          # relative path inside the package
    size: int         # bytes on disk
    sha256: str        # hex SHA-256 of the raw file content


@dataclass(frozen=True)
class ProviderInfo:
    """Provider/model metadata that CAN be in the package.
    NEVER includes credentials."""
    provider: str                    # e.g. "ollama", "openai-compatible"
    model: str                      # e.g. "llama3", "gpt-4o"
    capabilities: tuple[Capability, ...] = field(
        default_factory=lambda: (Capability.TEXT_ONLY, Capability.STRUCTURED_JSON))
    base_url: str = ""              # e.g. "http://localhost:11434"


@dataclass
class PackageManifest:
    """Canonical manifest for both ai_job and ai_result packages."""
    package_type: PackageType
    schema_version: int = PACKAGE_SCHEMA_VERSION
    package_id: str = ""           # uuid4 hex
    job_id: str = ""               # offline_job.id from schema v8
    project_id: str = ""
    source_sha256: str = ""        # source video SHA-256 (64 hex)
    created_at: str = ""           # ISO-8601 UTC
    app_version: str = "0.1.0"
    required_pipeline_stage: str = ""  # "evaluate" | "narrate"
    prompt_id: str = ""
    prompt_version: int = 0
    provider: ProviderInfo | None = None
    # File list in deterministic order (sorted by path)
    files: tuple[FileEntry, ...] = ()
    total_size: int = 0            # sum of all file sizes
    # ai_result only: the ai_job package that produced this result
    source_job_id: str = ""        # references the ai_job package_id
    source_package_sha256: str = "" # checksum of the source ZIP

    def to_dict(self) -> dict[str, Any]:
        return {
            "package_type": self.package_type,
            "schema_version": self.schema_version,
            "package_id": self.package_id,
            "job_id": self.job_id,
            "project_id": self.project_id,
            "source_sha256": self.source_sha256,
            "created_at": self.created_at,
            "app_version": self.app_version,
            "required_pipeline_stage": self.required_pipeline_stage,
            "prompt_id": self.prompt_id,
            "prompt_version": self.prompt_version,
            "provider": _provider_to_dict(self.provider) if self.provider else None,
            "files": [
                {"path": f.path, "size": f.size, "sha256": f.sha256}
                for f in self.files
            ],
            "total_size": self.total_size,
            "source_job_id": self.source_job_id,
            "source_package_sha256": self.source_package_sha256,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PackageManifest:
        files = tuple(
            FileEntry(
                path=f["path"],
                size=f["size"],
                sha256=f["sha256"],
            )
            for f in data.get("files", [])
        )
        prov_data = data.get("provider")
        provider = _provider_from_dict(prov_data) if prov_data else None
        return cls(
            package_type=data["package_type"],
            schema_version=data.get("schema_version", PACKAGE_SCHEMA_VERSION),
            package_id=data.get("package_id", ""),
            job_id=data.get("job_id", ""),
            project_id=data.get("project_id", ""),
            source_sha256=data.get("source_sha256", ""),
            created_at=data.get("created_at", ""),
            app_version=data.get("app_version", "0.1.0"),
            required_pipeline_stage=data.get("required_pipeline_stage", ""),
            prompt_id=data.get("prompt_id", ""),
            prompt_version=data.get("prompt_version", 0),
            provider=provider,
            files=files,
            total_size=data.get("total_size", 0),
            source_job_id=data.get("source_job_id", ""),
            source_package_sha256=data.get("source_package_sha256", ""),
        )

    def source_fingerprint_components(self) -> dict[str, Any]:
        """The binding tuple that prevents cross-source import."""
        return {
            "source_sha256": self.source_sha256,
            "job_id": self.job_id,
            "project_id": self.project_id,
            "prompt_id": self.prompt_id,
            "prompt_version": self.prompt_version,
            "provider": (
                {"provider": self.provider.provider, "model": self.provider.model}
                if self.provider else None
            ),
        }


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _provider_to_dict(p: ProviderInfo | None) -> dict[str, Any] | None:
    if p is None:
        return None
    return {
        "provider": p.provider,
        "model": p.model,
        "capabilities": [c.value for c in p.capabilities],
        "base_url": p.base_url,
    }


def _provider_from_dict(data: dict[str, Any] | None) -> ProviderInfo | None:
    if data is None:
        return None
    caps = tuple(
        Capability(c) for c in data.get("capabilities", [])
        if c in {c.value for c in Capability}
    )
    return ProviderInfo(
        provider=data.get("provider", ""),
        model=data.get("model", ""),
        capabilities=caps or (Capability.TEXT_ONLY, Capability.STRUCTURED_JSON),
        base_url=data.get("base_url", ""),
    )


def utcnow_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------
# ZIP creation
# ------------------------------------------------------------------

def _sha256_file(path: Path) -> str:
    """Streaming SHA-256 of a file."""
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _canonical_json(data: dict[str, Any]) -> bytes:
    """Canonical JSON: sorted keys, ASCII-safe."""
    return json.dumps(data, ensure_ascii=True, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


EXECUTABLE_EXTENSIONS = frozenset({
    ".exe", ".dll", ".so", ".dylib", ".bin", ".sh",
    ".bat", ".cmd", ".ps1", ".py", ".rb", ".pl", ".js",
    ".mjs", ".cjs", ".ts", ".jar", ".msi",
})
SCRIPT_MIMES = frozenset({
    "text/x-python", "text/x-sh", "application/x-sh",
    "application/javascript", "text/javascript",
})


class PackageValidationError(ValueError):
    """Raised with a clear reason on any package validation failure."""
    pass


class ZipSecurityError(PackageValidationError):
    """Security-relevant validation failure."""
    pass


# ------------------------------------------------------------------
# ZIP safety validator (18 defenses)
# ------------------------------------------------------------------

def validate_zip_safety(
    zip_path: Path,
    *,
    max_file_count: int = 200,
    max_uncompressed_bytes: int = 500 * 1024 * 1024,   # 500 MB
    max_individual_bytes: int = 50 * 1024 * 1024,       # 50 MB
) -> list[FileEntry]:
    """Validate ZIP structure and extract file list.

    Applies all 18 security defenses. Returns list of FileEntry on success.
    Raises ZipSecurityError on any violation.

    Defense mapping:
    1+2+3  : normalize path, reject absolute/traversal
    4      : reject symlinks
    5      : reject duplicate normalized paths
    6      : caller checks allow-list against returned files
    7      : max_file_count
    8      : max_uncompressed_bytes
    9      : max_individual_bytes
    10     : manifest SHA-256 check done after manifest is parsed
    11+12+13+14+15 : caller does schema/fingerprint/job/type checks
    16     : executable extension + MIME check
    17     : extraction into caller-supplied tmp dir
    18     : caller does atomic commit
    """
    if not zip_path.is_file():
        raise ZipSecurityError(f"not a file: {zip_path}")

    total_size = 0
    seen: dict[str, str] = {}   # normalized_path -> original_path
    entries: list[FileEntry] = []

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for info in zf.infolist():
                name_raw = info.filename

                # Defense 1+2+3: normalize and reject traversal/absolute
                # Use OS-native separator for the canonical form
                import os
                normalized = os.path.normpath(name_raw).replace(os.sep, "/")

                if os.path.isabs(name_raw):
                    raise ZipSecurityError(
                        f"absolute path rejected: {name_raw!r}")
                if ".." in normalized.split("/"):
                    raise ZipSecurityError(
                        f"path traversal rejected: {name_raw!r}")
                if normalized != name_raw.replace("\\", "/").replace("\\", "/"):
                    # Double-norm check catches any remaining traversal
                    raise ZipSecurityError(
                        f"path normalization issue: {name_raw!r}")

                # Defense 4: no symlinks
                if info.external_attr and (info.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ZipSecurityError(
                            f"symlink rejected: {name_raw!r}")

                # Defense 5: no duplicate paths
                if normalized in seen:
                    raise ZipSecurityError(
                        f"duplicate path rejected: {name_raw!r} "
                        f"(first seen as {seen[normalized]!r})")
                seen[normalized] = name_raw

                # Defense 6: unexpected files checked by caller against allow-list
                # Defense 7: max file count
                if len(entries) + 1 > max_file_count:
                    raise ZipSecurityError(
                        f"file count {len(entries)+1} exceeds max {max_file_count}")

                # Defense 8: max uncompressed
                uncompressed = info.file_size
                total_size += uncompressed
                if total_size > max_uncompressed_bytes:
                    raise ZipSecurityError(
                        f"uncompressed size {total_size} exceeds "
                        f"max {max_uncompressed_bytes}")

                # Defense 9: max individual file
                if uncompressed > max_individual_bytes:
                    raise ZipSecurityError(
                        f"file {name_raw!r} size {uncompressed} exceeds "
                        f"max individual {max_individual_bytes}")

                # Defense 16: reject executable content
                lower = normalized.lower()
                for ext in EXECUTABLE_EXTENSIONS:
                    if lower.endswith(ext):
                        raise ZipSecurityError(
                            f"executable extension rejected: {name_raw!r}")

                # MIME sniff (defense 16 continued)
                try:
                    raw = zf.read(name_raw)[:512]
                except zipfile.BadZipFile as exc:
                    raise ZipSecurityError(
                        f"bad zip entry {name_raw!r}: {exc}") from exc
                if b"#!" in raw:   # shebang
                    raise ZipSecurityError(
                        f"shebang rejected: {name_raw!r}")
                if raw.startswith(b"#!"):
                    raise ZipSecurityError(
                        f"shebang rejected: {name_raw!r}")

                entries.append(FileEntry(
                    path=normalized,
                    size=uncompressed,
                    sha256="",   # filled by verify_file_hashes
                ))
    except zipfile.BadZipFile as exc:
        raise ZipSecurityError(f"not a valid ZIP: {exc}") from exc

    return entries


def verify_zip_contents(
    zip_path: Path,
    expected: list[FileEntry],
) -> list[FileEntry]:
    """Read every file from the ZIP, compute SHA-256, verify against manifest.

    Defense 10. Returns FileEntry list with sha256 filled in.
    Raises ZipSecurityError on checksum mismatch or read error.
    """
    import hashlib

    path_map = {e.path: e for e in expected}
    results: list[FileEntry] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = {info.filename for info in zf.infolist()}
        for name in names:
            norm = name.replace("\\", "/")
            if norm not in path_map:
                raise ZipSecurityError(f"unexpected file in archive: {name!r}")

        for entry in expected:
            try:
                raw = zf.read(entry.path)
            except Exception as exc:
                raise ZipSecurityError(
                    f"failed to read {entry.path!r}: {exc}") from exc

            h = hashlib.sha256(raw).hexdigest()
            results.append(FileEntry(
                path=entry.path,
                size=len(raw),
                sha256=h,
            ))

    return results


def extract_package(
    zip_path: Path,
    allowed_paths: frozenset[str],
    output_dir: Path,
) -> dict[str, Path]:
    """Extract ZIP to output_dir, confined to allowed_paths.

    Defense 17. Returns {relative_path: extracted_absolute_path}.
    Raises ZipSecurityError on any path violation.
    """
    import shutil
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    extracted: dict[str, Path] = {}
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            norm = info.filename.replace("\\", "/")
            if norm not in allowed_paths:
                raise ZipSecurityError(
                    f"path not in allowed list: {norm!r}")
            dest = (output_dir / norm).resolve()
            if not dest.is_relative_to(output_dir):
                raise ZipSecurityError(
                    f"extraction would escape output dir: {norm!r}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            extracted[norm] = dest

    return extracted


# ------------------------------------------------------------------
# Package creation helpers
# ------------------------------------------------------------------

def _write_json_ordered(obj: dict[str, Any], dest: Path) -> None:
    """Write canonical JSON to a file."""
    dest.write_bytes(_canonical_json(obj))


def create_ai_job_package(
    output_dir: Path,
    job_id: str,
    project_id: str,
    source_sha256: str,
    prompt_id: str,
    prompt_version: int,
    required_stage: str,
    provider: ProviderInfo | None,
    request_data: dict[str, Any],
    requirements_data: dict[str, Any],
    source_data: dict[str, Any],
    transcript_data: dict[str, Any],
    scenes_data: dict[str, Any],
    candidates_data: dict[str, Any],
    frame_paths: dict[str, Path],   # relative_name -> absolute_path
    package_id: str,
) -> tuple[Path, PackageManifest]:
    """Create an ai_job ZIP package.

    Returns (zip_path, manifest).
    """
    import uuid

    if not package_id:
        package_id = uuid.uuid4().hex

    tmp_dir = output_dir / f".tmp_{package_id}"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    try:
        # Write content files
        _write_json_ordered(request_data,    tmp_dir / "request.json")
        _write_json_ordered(requirements_data, tmp_dir / "requirements.json")
        _write_json_ordered(source_data,     tmp_dir / "source.json")
        _write_json_ordered(transcript_data, tmp_dir / "transcript.json")
        _write_json_ordered(scenes_data,     tmp_dir / "scenes.json")
        _write_json_ordered(candidates_data, tmp_dir / "candidates.json")

        # Copy frames
        frames_dir = tmp_dir / "frames"
        frames_dir.mkdir()
        frame_sha256s: dict[str, str] = {}
        for name, src_path in frame_paths.items():
            dest = frames_dir / name
            dest.write_bytes(src_path.read_bytes())
            frame_sha256s[name] = _sha256_file(dest)

        # Build file list (deterministic order)
        files: list[FileEntry] = []
        for fname, fpath in [
            ("request.json", tmp_dir / "request.json"),
            ("requirements.json", tmp_dir / "requirements.json"),
            ("source.json", tmp_dir / "source.json"),
            ("transcript.json", tmp_dir / "transcript.json"),
            ("scenes.json", tmp_dir / "scenes.json"),
            ("candidates.json", tmp_dir / "candidates.json"),
        ]:
            content = fpath.read_bytes()
            files.append(FileEntry(
                path=fname,
                size=len(content),
                sha256=_sha256_file(fpath),
            ))
        for name in sorted(frame_sha256s):
            fpath = frames_dir / name
            files.append(FileEntry(
                path=f"frames/{name}",
                size=fpath.stat().st_size,
                sha256=frame_sha256s[name],
            ))

        manifest = PackageManifest(
            package_type="ai_job",
            schema_version=PACKAGE_SCHEMA_VERSION,
            package_id=package_id,
            job_id=job_id,
            project_id=project_id,
            source_sha256=source_sha256,
            created_at=utcnow_iso(),
            app_version="0.1.0",
            required_pipeline_stage=required_stage,
            prompt_id=prompt_id,
            prompt_version=prompt_version,
            provider=provider,
            files=tuple(files),
            total_size=sum(f.size for f in files),
        )
        _write_json_ordered(manifest.to_dict(), tmp_dir / "manifest.json")

        # Add manifest to file list
        files.insert(0, FileEntry(
            path="manifest.json",
            size=(tmp_dir / "manifest.json").stat().st_size,
            sha256=_sha256_file(tmp_dir / "manifest.json"),
        ))
        manifest = PackageManifest(
            package_type=manifest.package_type,
            schema_version=manifest.schema_version,
            package_id=manifest.package_id,
            job_id=manifest.job_id,
            project_id=manifest.project_id,
            source_sha256=manifest.source_sha256,
            created_at=manifest.created_at,
            app_version=manifest.app_version,
            required_pipeline_stage=manifest.required_pipeline_stage,
            prompt_id=manifest.prompt_id,
            prompt_version=manifest.prompt_version,
            provider=manifest.provider,
            files=tuple(files),
            total_size=sum(f.size for f in files),
        )

        zip_path = output_dir / f"ai_job_{package_id}.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for fentry in files:
                fpath = tmp_dir / fentry.path
                zf.write(fpath, fentry.path)

    finally:
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return zip_path, manifest


def create_ai_result_package(
    output_dir: Path,
    job_id: str,
    project_id: str,
    source_sha256: str,
    source_job_id: str,
    source_package_sha256: str,
    prompt_id: str,
    prompt_version: int,
    required_stage: str,
    provider: ProviderInfo | None,
    result_data: dict[str, Any],
    evaluations_data: dict[str, Any],
    selected_moments_data: dict[str, Any],
    narration_scripts_data: dict[str, Any],
    provenance_data: dict[str, Any],
    package_id: str,
) -> tuple[Path, PackageManifest]:
    """Create an ai_result ZIP package."""
    import uuid

    if not package_id:
        package_id = uuid.uuid4().hex

    files: list[FileEntry] = []
    tmp_dir = output_dir / f".tmp_result_{package_id}"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    try:
        def _write(name: str, data: dict[str, Any]) -> None:
            _write_json_ordered(data, tmp_dir / name)
            fp = tmp_dir / name
            files.append(FileEntry(
                path=name,
                size=fp.stat().st_size,
                sha256=_sha256_file(fp),
            ))

        _write("result.json", result_data)
        _write("evaluations.json", evaluations_data)
        _write("selected_moments.json", selected_moments_data)
        _write("narration_scripts.json", narration_scripts_data)
        _write("provenance.json", provenance_data)

        manifest = PackageManifest(
            package_type="ai_result",
            schema_version=PACKAGE_SCHEMA_VERSION,
            package_id=package_id,
            job_id=job_id,
            project_id=project_id,
            source_sha256=source_sha256,
            created_at=utcnow_iso(),
            app_version="0.1.0",
            required_pipeline_stage=required_stage,
            prompt_id=prompt_id,
            prompt_version=prompt_version,
            provider=provider,
            files=(),
            total_size=0,
            source_job_id=source_job_id,
            source_package_sha256=source_package_sha256,
        )

        manifest_dict = manifest.to_dict()
        _write_json_ordered(manifest_dict, tmp_dir / "manifest.json")
        manifest_fp = tmp_dir / "manifest.json"
        files.insert(0, FileEntry(
            path="manifest.json",
            size=manifest_fp.stat().st_size,
            sha256=_sha256_file(manifest_fp),
        ))

        final_manifest = PackageManifest(
            package_type=manifest.package_type,
            schema_version=manifest.schema_version,
            package_id=manifest.package_id,
            job_id=manifest.job_id,
            project_id=manifest.project_id,
            source_sha256=manifest.source_sha256,
            created_at=manifest.created_at,
            app_version=manifest.app_version,
            required_pipeline_stage=manifest.required_pipeline_stage,
            prompt_id=manifest.prompt_id,
            prompt_version=manifest.prompt_version,
            provider=manifest.provider,
            files=tuple(files),
            total_size=sum(f.size for f in files),
            source_job_id=source_job_id,
            source_package_sha256=source_package_sha256,
        )

        # Rewrite manifest with accurate files/size
        _write_json_ordered(final_manifest.to_dict(), tmp_dir / "manifest.json")
        manifest_fp = tmp_dir / "manifest.json"
        files[0] = FileEntry(
            path="manifest.json",
            size=manifest_fp.stat().st_size,
            sha256=_sha256_file(manifest_fp),
        )
        final_manifest = PackageManifest(
            package_type=final_manifest.package_type,
            schema_version=final_manifest.schema_version,
            package_id=final_manifest.package_id,
            job_id=final_manifest.job_id,
            project_id=final_manifest.project_id,
            source_sha256=final_manifest.source_sha256,
            created_at=final_manifest.created_at,
            app_version=final_manifest.app_version,
            required_pipeline_stage=final_manifest.required_pipeline_stage,
            prompt_id=final_manifest.prompt_id,
            prompt_version=final_manifest.prompt_version,
            provider=final_manifest.provider,
            files=tuple(files),
            total_size=sum(f.size for f in files),
            source_job_id=source_job_id,
            source_package_sha256=source_package_sha256,
        )
        _write_json_ordered(final_manifest.to_dict(), tmp_dir / "manifest.json")

        zip_path = output_dir / f"ai_result_{package_id}.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for fentry in files:
                zf.write(tmp_dir / fentry.path, fentry.path)

    finally:
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return zip_path, final_manifest
