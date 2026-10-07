"""Offline AI package workflow (Phase 10, ADR-022).

``ai.export``  — Computer A: assemble compact job package → removable media
``ai.import``  — Computer A: validate + apply result package

Computer B uses the standalone ssf-ai-worker CLI (offline/cli.py) which
shares the package model but runs without the main DB.
"""

from .model import (
    OFFLINE_JOB_TRANSITIONS,
    TERMINAL_OFFLINE_STATUSES,
    OfflineJobRepository,
    OfflineJobStatus,
    serialize_offline_job,
)
from .package import (
    PACKAGE_SCHEMA_VERSION,
    Capability,
    FileEntry,
    PackageManifest,
    PackageStatus,
    PackageType,
    PackageValidationError,
    ProviderInfo,
    ZipSecurityError,
    create_ai_job_package,
    create_ai_result_package,
    extract_package,
    utcnow_iso,
    validate_zip_safety,
    verify_zip_contents,
)
from .runner import OfflineRunner
from .service import (
    MAX_FRAME_BYTES,
    MAX_FRAME_COUNT,
    MAX_FRAME_DIMENSION,
    MAX_TOTAL_FRAME_BYTES,
    CapabilityError,
    ExportContext,
    ImportContext,
    ImportResult,
    OfflineError,
    OfflineImportError,
    PromptUnavailableError,
    SourceFingerprintMismatch,
    export_offline_job,
    import_offline_result,
    inspect_package,
)

__all__ = [
    # model
    "OfflineJobRepository",
    "OfflineJobStatus",
    "OFFLINE_JOB_TRANSITIONS",
    "TERMINAL_OFFLINE_STATUSES",
    "serialize_offline_job",
    # runner
    "OfflineRunner",
    # package
    "PACKAGE_SCHEMA_VERSION",
    "Capability",
    "FileEntry",
    "PackageManifest",
    "PackageStatus",
    "PackageType",
    "ProviderInfo",
    "PackageValidationError",
    "ZipSecurityError",
    "create_ai_job_package",
    "create_ai_result_package",
    "extract_package",
    "inspect_package",
    "validate_zip_safety",
    "verify_zip_contents",
    "utcnow_iso",
    # service
    "OfflineError",
    "OfflineImportError",
    "PromptUnavailableError",
    "CapabilityError",
    "SourceFingerprintMismatch",
    "ExportContext",
    "ImportContext",
    "ImportResult",
    "export_offline_job",
    "import_offline_result",
    "MAX_FRAME_COUNT",
    "MAX_FRAME_DIMENSION",
    "MAX_FRAME_BYTES",
    "MAX_TOTAL_FRAME_BYTES",
]
