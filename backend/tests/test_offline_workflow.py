"""Offline package workflow tests (Stabilize phase).

Tests the 18-security-defense offline package pipeline:
  - ZIP safety validation (validate_zip_safety)
  - Content verification (verify_zip_contents)
  - Confined extraction (extract_package)
  - Happy-path result package creation (create_ai_result_package)
  - Result import with full validation chain (import_offline_result)

Each test hits at least one real defense. No fake assert-True-only tests.
"""

from __future__ import annotations

import io
import json
import os
import zipfile
from pathlib import Path

import pytest

from shorts_factory.offline.package import (
    EXECUTABLE_EXTENSIONS,
    Capability,
    FileEntry,
    PackageManifest,
    ProviderInfo,
    ZipSecurityError,
    create_ai_result_package,
    extract_package,
    utcnow_iso,
    validate_zip_safety,
    verify_zip_contents,
)
from shorts_factory.offline.service import (
    ImportContext,
    _validate_evaluations,
    _validate_narration_scripts,
    _verify_capabilities,
    import_offline_result,
    inspect_package,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _capabilities(**kwargs) -> tuple[Capability, ...]:
    """Build a capabilities tuple from kwarg bools."""
    caps = []
    for name, on in kwargs.items():
        if on:
            caps.append(Capability[name.upper()])
    return tuple(caps)


def _make_row(
    *,
    id: str = "oj-test",
    source_sha256: str | None = None,
    project_id: str = "proj-1",
    prompt_id: str = "moment-selection/evaluate-v1.md",
    prompt_version: int = 1,
    provider: str = "ollama",
    model: str = "llama3",
    candidate_ids: list[str] | None = None,
) -> dict:
    """Minimal offline_job row for import validation."""
    return {
        "id": id,
        "source_sha256": source_sha256 or ("a" * 64),
        "project_id": project_id,
        "prompt_id": prompt_id,
        "prompt_version": prompt_version,
        "provider": provider,
        "model": model,
        "candidate_ids": candidate_ids or ["c1", "c2"],
    }


def _happy_provenance() -> dict:
    return {
        "exported_at": utcnow_iso(),
        "processing_status": "completed",
    }


def _happy_evaluations(cids: list[str]) -> dict:
    return {
        "evaluations": [
            {
                "candidate_id": cid,
                "reasoning": f"candidate {cid} looks good",
                "recommendation": "include",
            }
            for cid in cids
        ]
    }


def _happy_narration(cids: list[str]) -> dict:
    return {
        "scripts": [
            {
                "candidate_id": cid,
                "segments": [
                    {"text": f"Hello from {cid}."},
                    {"text": "This is the narration script."},
                ],
            }
            for cid in cids
        ]
    }


def _happy_result(cids: list[str]) -> dict:
    return {
        "result": "ok",
        "scores": {cid: 0.85 for cid in cids},
    }


def _happy_moments() -> dict:
    return {"moments": [{"candidate_id": "c1", "start_s": 5.0, "end_s": 30.0}]}


def _make_result_zip(
    output_dir: Path,
    *,
    row: dict,
    extra_files: dict[str, str] | None = None,
    missing_files: set[str] | None = None,
    wrong_type: bool = False,
    wrong_job_id: str | None = None,
    wrong_source: str | None = None,
    wrong_prompt_version: int | None = None,
    no_provider: bool = False,
    narration_scripts: dict | None = None,
    evaluations: dict | None = None,
    package_id: str = "pkg-abc123",
    extra_provider_caps: list[str] | None = None,
) -> Path:
    """Build a result ZIP that matches (or intentionally violates) the row."""
    src_sha = wrong_source or row["source_sha256"]
    job_id = wrong_job_id or row["id"]

    evaluations_data = evaluations or _happy_evaluations(row["candidate_ids"])
    narration_data = narration_scripts if narration_scripts is not None else {"scripts": []}
    provenance_data = _happy_provenance()
    result_data = _happy_result(row["candidate_ids"])
    moments_data = _happy_moments()

    required = {
        "manifest.json": None,
        "result.json": json.dumps(result_data),
        "evaluations.json": json.dumps(evaluations_data),
        "selected_moments.json": json.dumps(moments_data),
        "narration_scripts.json": json.dumps(narration_data),
        "provenance.json": json.dumps(provenance_data),
    }
    if extra_files:
        for name, content in extra_files.items():
            required[name] = content

    if missing_files:
        for name in missing_files:
            del required[name]

    pkg_type = "ai_job" if wrong_type else "ai_result"
    prov: ProviderInfo | None = None
    if not no_provider:
        caps = _capabilities(TEXT_ONLY=True, STRUCTURED_JSON=True)
        prov = ProviderInfo(provider=row["provider"], model=row["model"],
                            capabilities=caps, base_url="http://localhost:11434")

    manifest_dict = {
        "package_type": pkg_type,
        "schema_version": 1,
        "package_id": package_id,
        "job_id": job_id,
        "project_id": row["project_id"],
        "source_sha256": src_sha,
        "created_at": utcnow_iso(),
        "app_version": "0.1.0",
        "required_pipeline_stage": "evaluate",
        "prompt_id": row["prompt_id"],
        "prompt_version": (
            wrong_prompt_version if wrong_prompt_version is not None
            else row["prompt_version"]
        ),
        "provider": {
            "provider": row["provider"],
            "model": row["model"],
            "capabilities": (
                extra_provider_caps
                if extra_provider_caps is not None
                else [c.value for c in (prov.capabilities if prov else [Capability.TEXT_ONLY])]
            ),
            "base_url": "http://localhost:11434",
        } if prov or not no_provider else None,
        "files": [],
        "total_size": 0,
        "source_job_id": "src-job-1",
        "source_package_sha256": "b" * 64,
    }

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in required.items():
            if name == "manifest.json":
                zf.writestr(name, json.dumps(manifest_dict, indent=2))
            elif content is not None:
                zf.writestr(name, content)

    zip_path = output_dir / f"{pkg_type}_{package_id}.zip"
    zip_path.write_bytes(zip_buf.getvalue())
    return zip_path


def _manual_zip(output_dir: Path, files: dict[str, bytes]) -> Path:
    """ZIP with raw bytes, no helper."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    path = output_dir / "manual.zip"
    path.write_bytes(buf.getvalue())
    return path


# ---------------------------------------------------------------------------
# validate_zip_safety — security defenses
# ---------------------------------------------------------------------------

class TestZipSafety:
    """18 defenses tested individually."""

    def test_not_a_zip(self, tmp_path: Path) -> None:
        txt = tmp_path / "nope.txt"
        txt.write_text("this is not a zip")
        with pytest.raises(ZipSecurityError, match="not a valid ZIP"):
            validate_zip_safety(txt)

    def test_absolute_path_rejected(self, tmp_path: Path) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("/etc/passwd", b"root:x:0:0")
        p = tmp_path / "abs.zip"
        p.write_bytes(buf.getvalue())
        with pytest.raises(ZipSecurityError, match="absolute path"):
            validate_zip_safety(p)

    def test_dotdot_traversal_rejected(self, tmp_path: Path) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("../../../etc/passwd", b"hax")
        p = tmp_path / "dotdot.zip"
        p.write_bytes(buf.getvalue())
        with pytest.raises(ZipSecurityError, match="path traversal"):
            validate_zip_safety(p)

    def test_symlink_via_external_attr(self, tmp_path: Path) -> None:
        """ZipInfo.external_attr marks symlink on unix: 0o120777 << 16."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            info = zipfile.ZipInfo(filename="link.txt")
            # S_IFLNK = 0o120000; external_attr encodes mode at bits 16+
            info.external_attr = 0o120777 << 16
            info.file_size = 0
            zf.writestr(info, b"target")
        p = tmp_path / "symlink.zip"
        p.write_bytes(buf.getvalue())
        with pytest.raises(ZipSecurityError, match="symlink"):
            validate_zip_safety(p)

    def test_duplicate_normalized_path(self, tmp_path: Path) -> None:
        """Duplicate paths that normalize to the same string via backslash."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("sub/x.json", b'{"a":1}')
            # On Linux backslash is NOT a path separator; normpath on "sub\x.json"
            # first replaces "\" with "/" giving "sub/x.json" — which then hits the
            # double-norm check (normalized != raw slash-replaced).
            # So the defense fires, just as "path normalization issue" on Linux.
            zf.writestr("sub\\x.json", b'{"b":2}')
        p = tmp_path / "dup.zip"
        p.write_bytes(buf.getvalue())
        # Fires either as "duplicate" or as "path normalization issue"
        with pytest.raises(ZipSecurityError,
                          match="duplicate|normalization"):
            validate_zip_safety(p)

    def test_executable_extension_rejected(self, tmp_path: Path) -> None:
        for ext in sorted(EXECUTABLE_EXTENSIONS):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr(f"script{ext}", b"echo hax")
            p = tmp_path / f"exec{ext}.zip"
            p.write_bytes(buf.getvalue())
            with pytest.raises(ZipSecurityError, match="executable extension"):
                validate_zip_safety(p)

    def test_shebang_rejected(self, tmp_path: Path) -> None:
        buf = io.BytesIO()
        # Use .txt to avoid hitting the EXECUTABLE_EXTENSIONS check first
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("script.txt", b"#!/bin/bash\necho pwned")
        p = tmp_path / "shebang.zip"
        p.write_bytes(buf.getvalue())
        with pytest.raises(ZipSecurityError, match="shebang"):
            validate_zip_safety(p)

    def test_max_file_count_enforced(self, tmp_path: Path) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for i in range(10):
                zf.writestr(f"file{i}.json", b'{"n":1}')
        p = tmp_path / "count.zip"
        p.write_bytes(buf.getvalue())
        with pytest.raises(ZipSecurityError, match="file count"):
            validate_zip_safety(p, max_file_count=5)

    def test_max_uncompressed_bytes_enforced(self, tmp_path: Path) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("big.json", b"x" * 1024)
        p = tmp_path / "big.zip"
        p.write_bytes(buf.getvalue())
        with pytest.raises(ZipSecurityError, match="uncompressed size"):
            validate_zip_safety(p, max_uncompressed_bytes=256)

    def test_max_individual_bytes_enforced(self, tmp_path: Path) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("huge.json", b"x" * 1024)
        p = tmp_path / "huge.zip"
        p.write_bytes(buf.getvalue())
        with pytest.raises(ZipSecurityError, match="exceeds.*max individual"):
            validate_zip_safety(p, max_individual_bytes=256)

    def test_normalize_backslash_not_needed(self, tmp_path: Path) -> None:
        """Clean slash-paths should pass normalization check."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("sub/dir/file.json", b'{"ok":true}')
        p = tmp_path / "clean.zip"
        p.write_bytes(buf.getvalue())
        entries = validate_zip_safety(p)
        assert len(entries) == 1
        assert entries[0].path == "sub/dir/file.json"

    def test_not_a_file(self, tmp_path: Path) -> None:
        with pytest.raises(ZipSecurityError, match="not a file"):
            validate_zip_safety(tmp_path / "missing.zip")


# ---------------------------------------------------------------------------
# verify_zip_contents
# ---------------------------------------------------------------------------

class TestVerifyZipContents:
    def test_unexpected_file_rejected(self, tmp_path: Path) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("allowed.json", b'{"ok":true}')
            zf.writestr("not_allowed.json", b'{"bad":true}')
        p = tmp_path / "unexpected.zip"
        p.write_bytes(buf.getvalue())
        expected = [FileEntry(path="allowed.json", size=14, sha256="")]
        with pytest.raises(ZipSecurityError, match="unexpected file in archive"):
            verify_zip_contents(p, expected)

    def test_sha256_filled(self, tmp_path: Path) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("data.json", b'{"hello":"world"}')
        p = tmp_path / "sha.zip"
        p.write_bytes(buf.getvalue())
        expected = [FileEntry(path="data.json", size=17, sha256="")]
        result = verify_zip_contents(p, expected)
        assert result[0].sha256 != ""
        assert len(result[0].sha256) == 64  # hex SHA-256

    def test_corrupt_entry_rejected(self, tmp_path: Path) -> None:
        """Corrupt an entry's CRC-32 in the ZIP central directory: the entry
        reads and decompresses fine but CRC check fails."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("good.json", b'{"ok":true}')
        # Find the CRC-32 in the central directory record and flip a byte.
        data = bytearray(buf.getvalue())
        CD_SIG = b"PK\x01\x02"
        crc_offset = None
        for i in range(len(data) - 4):
            if data[i:i+4] == CD_SIG:
                # CRC-32 is at offset 16 within each central directory header
                crc_offset = i + 16
                break
        assert crc_offset is not None
        # Flip a byte in the CRC field so it doesn't match the real data
        data[crc_offset] ^= 0xFF
        p = tmp_path / "corrupt.zip"
        p.write_bytes(bytes(data))
        expected = [FileEntry(path="good.json", size=14, sha256="")]
        with pytest.raises(ZipSecurityError, match="failed to read.*Bad CRC"):
            verify_zip_contents(p, expected)


# ---------------------------------------------------------------------------
# extract_package — confinement
# ---------------------------------------------------------------------------

class TestExtractPackage:
    def test_path_outside_allowed_rejected(self, tmp_path: Path) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("allowed.json", b'{"ok":true}')
            zf.writestr("outside.json", b'{"bad":true}')
        p = tmp_path / "confine.zip"
        p.write_bytes(buf.getvalue())
        allowed = frozenset({"allowed.json"})
        out = tmp_path / "out"
        out.mkdir()
        with pytest.raises(ZipSecurityError, match="not in allowed list"):
            extract_package(p, allowed, out)

    def test_extraction_produces_files(self, tmp_path: Path) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("a.json", b'{"a":1}')
            zf.writestr("b.json", b'{"b":2}')
        p = tmp_path / "extract.zip"
        p.write_bytes(buf.getvalue())
        allowed = frozenset({"a.json", "b.json"})
        out = tmp_path / "out"
        out.mkdir()
        extracted = extract_package(p, allowed, out)
        assert set(extracted.keys()) == {"a.json", "b.json"}
        assert json.loads(extracted["a.json"].read_text()) == {"a": 1}
        assert json.loads(extracted["b.json"].read_text()) == {"b": 2}


# ---------------------------------------------------------------------------
# create_ai_result_package + manifest round-trip
# ---------------------------------------------------------------------------

class TestResultPackageCreation:
    def test_roundtrip_manifest(self, tmp_path: Path) -> None:
        evaluations = _happy_evaluations(["c1", "c2"])
        narration = _happy_narration(["c1", "c2"])
        provenance = _happy_provenance()
        zip_path, manifest = create_ai_result_package(
            output_dir=tmp_path,
            job_id="job-1",
            project_id="proj-1",
            source_sha256="a" * 64,
            source_job_id="src-job",
            source_package_sha256="b" * 64,
            prompt_id="moment-selection/evaluate-v1.md",
            prompt_version=1,
            required_stage="evaluate",
            provider=ProviderInfo(provider="ollama", model="llama3",
                                  capabilities=_capabilities(TEXT_ONLY=True, STRUCTURED_JSON=True)),
            result_data=_happy_result(["c1", "c2"]),
            evaluations_data=evaluations,
            selected_moments_data=_happy_moments(),
            narration_scripts_data=narration,
            provenance_data=provenance,
            package_id="test-pkg",
        )
        assert zip_path.exists()
        assert manifest.package_type == "ai_result"
        assert manifest.job_id == "job-1"
        assert manifest.source_sha256 == "a" * 64
        assert len(manifest.files) >= 6  # manifest + 5 content files

        # Verify manifest round-trips through dict
        d = manifest.to_dict()
        restored = PackageManifest.from_dict(d)
        assert restored.job_id == manifest.job_id
        assert restored.source_sha256 == manifest.source_sha256
        assert restored.package_type == manifest.package_type

    def test_source_fingerprint_components(self, tmp_path: Path) -> None:
        evaluations = _happy_evaluations(["c1"])
        zip_path, manifest = create_ai_result_package(
            output_dir=tmp_path,
            job_id="oj-x",
            project_id="proj-x",
            source_sha256="c" * 64,
            source_job_id="src-x",
            source_package_sha256="d" * 64,
            prompt_id="moment-selection/evaluate-v1.md",
            prompt_version=1,
            required_stage="evaluate",
            provider=ProviderInfo(provider="ollama", model="llama3",
                                  capabilities=_capabilities(TEXT_ONLY=True, STRUCTURED_JSON=True)),
            result_data={"ok": True},
            evaluations_data=evaluations,
            selected_moments_data={"moments": []},
            narration_scripts_data={"scripts": []},
            provenance_data={"exported_at": utcnow_iso(), "processing_status": "completed"},
            package_id="fp-pkg",
        )
        comps = manifest.source_fingerprint_components()
        assert comps["source_sha256"] == "c" * 64
        assert comps["job_id"] == "oj-x"
        assert comps["project_id"] == "proj-x"
        assert comps["prompt_id"] == "moment-selection/evaluate-v1.md"
        assert comps["prompt_version"] == 1
        assert comps["provider"] == {"provider": "ollama", "model": "llama3"}


# ---------------------------------------------------------------------------
# import_offline_result — validation chain
# ---------------------------------------------------------------------------

class TestImportOfflineResult:
    def test_happy_path(self, tmp_path: Path) -> None:
        row = _make_row()
        zip_path = _make_result_zip(tmp_path, row=row)
        out = tmp_path / "ai_results"
        out.mkdir()
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=zip_path,
            output_dir=out,
        ))
        assert result.success is True
        assert result.offline_job_id == row["id"]
        assert result.package_id != ""
        assert result.candidates_updated == 2
        assert result.validation_errors == []

    def test_wrong_package_type_rejected(self, tmp_path: Path) -> None:
        row = _make_row()
        zip_path = _make_result_zip(tmp_path, row=row, wrong_type=True)
        out = tmp_path / "ai_results"
        out.mkdir()
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=zip_path,
            output_dir=out,
        ))
        assert result.success is False
        assert any("wrong package type" in e for e in result.validation_errors)

    def test_job_id_mismatch_rejected(self, tmp_path: Path) -> None:
        row = _make_row()
        zip_path = _make_result_zip(tmp_path, row=row, wrong_job_id="other-job")
        out = tmp_path / "ai_results"
        out.mkdir()
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=zip_path,
            output_dir=out,
        ))
        assert result.success is False
        assert any("job ID mismatch" in e for e in result.validation_errors)

    def test_source_sha256_mismatch_rejected(self, tmp_path: Path) -> None:
        row = _make_row()
        zip_path = _make_result_zip(tmp_path, row=row, wrong_source="c" * 64)
        out = tmp_path / "ai_results"
        out.mkdir()
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=zip_path,
            output_dir=out,
        ))
        assert result.success is False
        assert any("fingerprint mismatch" in e or "source" in e.lower()
                   for e in result.validation_errors)

    def test_missing_required_file_rejected(self, tmp_path: Path) -> None:
        row = _make_row()
        zip_path = _make_result_zip(tmp_path, row=row,
                                    missing_files={"evaluations.json"})
        out = tmp_path / "ai_results"
        out.mkdir()
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=zip_path,
            output_dir=out,
        ))
        assert result.success is False
        assert any("missing required files" in e for e in result.validation_errors)

    def test_bad_zip_rejected(self, tmp_path: Path) -> None:
        row = _make_row()
        bad = tmp_path / "bad.zip"
        bad.write_text("not a zip at all")
        out = tmp_path / "ai_results"
        out.mkdir()
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=bad,
            output_dir=out,
        ))
        assert result.success is False
        assert any("not a valid ZIP" in e for e in result.validation_errors)

    def test_empty_evaluations_rejected(self, tmp_path: Path) -> None:
        row = _make_row(candidate_ids=["c1"])
        zip_path = _make_result_zip(tmp_path, row=row,
                                    evaluations={"evaluations": []})
        out = tmp_path / "ai_results"
        out.mkdir()
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=zip_path,
            output_dir=out,
        ))
        assert result.success is False
        assert any("empty" in e.lower() for e in result.validation_errors)

    def test_unknown_candidate_in_evaluation_rejected(self, tmp_path: Path) -> None:
        row = _make_row(candidate_ids=["c1", "c2"])
        zip_path = _make_result_zip(tmp_path, row=row,
                                    evaluations={
                                        "evaluations": [
                                            {"candidate_id": "c1", "reasoning": "ok",
                                             "recommendation": "include"},
                                            # c99 is not in candidate_ids
                                            {"candidate_id": "c99", "reasoning": "bad",
                                             "recommendation": "exclude"},
                                        ]
                                    })
        out = tmp_path / "ai_results"
        out.mkdir()
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=zip_path,
            output_dir=out,
        ))
        assert result.success is False
        assert any("c99" in e for e in result.validation_errors)

    def test_duplicate_evaluation_rejected(self, tmp_path: Path) -> None:
        row = _make_row(candidate_ids=["c1", "c2"])
        zip_path = _make_result_zip(tmp_path, row=row,
                                    evaluations={
                                        "evaluations": [
                                            {"candidate_id": "c1", "reasoning": "ok",
                                             "recommendation": "include"},
                                            {"candidate_id": "c1", "reasoning": "dup",
                                             "recommendation": "include"},
                                        ]
                                    })
        out = tmp_path / "ai_results"
        out.mkdir()
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=zip_path,
            output_dir=out,
        ))
        assert result.success is False
        assert any("duplicate" in e.lower() for e in result.validation_errors)

    def test_missing_required_evaluation_fields_rejected(self, tmp_path: Path) -> None:
        row = _make_row(candidate_ids=["c1"])
        # Missing "reasoning" field
        zip_path = _make_result_zip(tmp_path, row=row,
                                    evaluations={
                                        "evaluations": [
                                            {"candidate_id": "c1",
                                             "recommendation": "include"},
                                        ]
                                    })
        out = tmp_path / "ai_results"
        out.mkdir()
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=zip_path,
            output_dir=out,
        ))
        assert result.success is False
        assert any("missing required field" in e for e in result.validation_errors)

    def test_narration_with_timestamps_rejected(self, tmp_path: Path) -> None:
        row = _make_row(candidate_ids=["c1"])
        zip_path = _make_result_zip(tmp_path, row=row,
                                    narration_scripts={
                                        "scripts": [
                                            {
                                                "candidate_id": "c1",
                                                "segments": [
                                                    {"text": "Hello.", "start_s": 0.0,
                                                     "end_s": 1.5},
                                                ],
                                            }
                                        ]
                                    })
        out = tmp_path / "ai_results"
        out.mkdir()
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=zip_path,
            output_dir=out,
        ))
        assert result.success is False
        assert any("timestamps" in e for e in result.validation_errors)

    def test_narration_empty_segment_text_rejected(self, tmp_path: Path) -> None:
        row = _make_row(candidate_ids=["c1"])
        zip_path = _make_result_zip(tmp_path, row=row,
                                    narration_scripts={
                                        "scripts": [
                                            {
                                                "candidate_id": "c1",
                                                "segments": [
                                                    {"text": "Hello."},
                                                    {"text": ""},  # empty
                                                ],
                                            }
                                        ]
                                    })
        out = tmp_path / "ai_results"
        out.mkdir()
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=zip_path,
            output_dir=out,
        ))
        assert result.success is False
        assert any("empty text" in e for e in result.validation_errors)

    def test_narration_scripts_require_narration_capability(self, tmp_path: Path) -> None:
        """If narration scripts are present but provider has no NARRATION cap,
        the import must fail clearly."""
        row = _make_row(candidate_ids=["c1"])
        # Explicitly declare a provider without NARRATION capability.
        # no_provider=True makes manifest.provider=None → fingerprint mismatch fires first.
        # So we give a provider that matches the row's fingerprint but lacks NARRATION.
        limited_caps = [c.value for c in _capabilities(TEXT_ONLY=True,
                                                        STRUCTURED_JSON=True)]
        zip_path = _make_result_zip(tmp_path, row=row,
                                    narration_scripts={
                                        "scripts": [
                                            {
                                                "candidate_id": "c1",
                                                "segments": [{"text": "Hello."}],
                                            }
                                        ]
                                    },
                                    # Override provider caps in the manifest
                                    extra_provider_caps=limited_caps)
        out = tmp_path / "ai_results"
        out.mkdir()
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=zip_path,
            output_dir=out,
        ))
        assert result.success is False
        assert any("capabilities" in e.lower() or "NARRATION" in e
                   for e in result.validation_errors)

    def test_transactional_no_mutation_on_failure(self, tmp_path: Path) -> None:
        """Validation errors must leave the output_dir untouched."""
        row = _make_row(candidate_ids=["c1"])
        zip_path = _make_result_zip(tmp_path, row=row,
                                    missing_files={"provenance.json"})
        out = tmp_path / "ai_results"
        out.mkdir()
        before = set(os.listdir(out))
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=zip_path,
            output_dir=out,
        ))
        assert result.success is False
        # Nothing should have been written to the output dir
        assert set(os.listdir(out)) == set(before)

    def test_prompt_version_mismatch_rejected(self, tmp_path: Path) -> None:
        row = _make_row()
        zip_path = _make_result_zip(tmp_path, row=row,
                                    wrong_prompt_version=99)
        out = tmp_path / "ai_results"
        out.mkdir()
        result = import_offline_result(ImportContext(
            offline_job_row=row,
            result_zip_path=zip_path,
            output_dir=out,
        ))
        assert result.success is False
        assert any("version" in e.lower() for e in result.validation_errors)


# ---------------------------------------------------------------------------
# _validate_evaluations / _validate_narration_scripts / _verify_capabilities
# ---------------------------------------------------------------------------

class TestEvaluationsValidation:
    def test_not_a_list_rejected(self) -> None:
        errors = _validate_evaluations({"evaluations": "not a list"}, ["c1"])
        assert any("must be a list" in e for e in errors)

    def test_not_an_object_rejected(self) -> None:
        errors = _validate_evaluations({"evaluations": [42, "string"]}, ["c1"])
        assert any("not an object" in e for e in errors)
        assert not any("TypeError" in e for e in errors)  # regression: no crash


class TestNarrationScriptsValidation:
    def test_timestamps_rejected(self) -> None:
        errors = _validate_narration_scripts(
            {
                "scripts": [
                    {
                        "candidate_id": "c1",
                        "segments": [{"text": "hi", "start_s": 1.0, "end_s": 2.0}],
                    }
                ]
            },
            ["c1"],
        )
        assert any("timestamps" in e for e in errors)

    def test_duplicate_script_rejected(self) -> None:
        errors = _validate_narration_scripts(
            {
                "scripts": [
                    {"candidate_id": "c1", "segments": [{"text": "first"}]},
                    {"candidate_id": "c1", "segments": [{"text": "dup"}]},
                ]
            },
            ["c1"],
        )
        assert any("duplicate" in e.lower() for e in errors)


class TestVerifyCapabilities:
    def test_no_provider_ok_for_text_only(self) -> None:
        _verify_capabilities(None, {Capability.TEXT_ONLY, Capability.STRUCTURED_JSON})

    def test_no_provider_fails_with_narration(self) -> None:
        from shorts_factory.offline.service import CapabilityError
        with pytest.raises(CapabilityError):
            _verify_capabilities(None, {Capability.NARRATION})

    def test_missing_capability_rejected(self) -> None:
        from shorts_factory.offline.service import CapabilityError
        prov = ProviderInfo(provider="test", model="m",
                             capabilities=_capabilities(TEXT_ONLY=True))
        with pytest.raises(CapabilityError, match="does not support"):
            _verify_capabilities(prov, {Capability.TEXT_ONLY, Capability.NARRATION})


# ---------------------------------------------------------------------------
# inspect_package
# ---------------------------------------------------------------------------

class TestInspectPackage:
    def test_valid_package(self, tmp_path: Path) -> None:
        row = _make_row()
        zip_path = _make_result_zip(tmp_path, row=row)
        info = inspect_package(zip_path)
        assert info["archive_valid"] is True
        assert info.get("package_type") == "ai_result"

    def test_malformed_zip(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.zip"
        bad.write_text("not a zip")
        info = inspect_package(bad)
        assert "error" in info

    def test_missing_manifest(self, tmp_path: Path) -> None:
        zip_path = _manual_zip(tmp_path, {
            "result.json": b'{"ok":true}',
        })
        info = inspect_package(zip_path)
        assert "error" in info
