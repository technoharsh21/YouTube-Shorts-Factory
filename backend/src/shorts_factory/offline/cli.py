"""Standalone AI Worker CLI for Computer B (offline processing).

Phase 10 — ADR-022.

Computer B has no network connection to Computer A. It processes ai_job
packages and emits ai_result packages. It uses the same AI provider
abstraction (LLMProvider) and PromptRegistry as Computer A — no duplication
of AI logic.

Commands::

    ssf-ai-worker inspect <package.zip>
    ssf-ai-worker validate <package.zip>
    ssf-ai-worker process <package.zip> [--output-dir .]
    ssf-ai-worker status <package.zip>

Environment on Computer B::

    SSF_AI_PROVIDER=ollama|openai-compatible|gemini|mock|none
    SSF_AI_MODEL=...
    SSF_AI_BASE_URL=http://localhost:11434   # for ollama/openai-compatible
    SSF_AI_API_KEY=...                       # optional, not from package

Credentials come from the local environment only — never from the package.
"""

from __future__ import annotations

import json
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

from ..ai.evaluation import evaluate_batch
from ..ai.providers import LLMProvider, make_provider
from ..ai.registry import (
    NARRATE_PROMPT_PATH,
    PromptError,
    load_prompt,
)
from ..candidates.requirements import ShortRequirements
from ..narration.generate import generate_narration
from .package import (
    PackageManifest,
    ProviderInfo,
    ZipSecurityError,
    create_ai_result_package,
    extract_package,
    utcnow_iso,
    validate_zip_safety,
    verify_zip_contents,
)

# ------------------------------------------------------------------
# Exit codes
# ------------------------------------------------------------------

EXIT_OK = 0
EXIT_USAGE = 1
EXIT_VALIDATION_FAILED = 2
EXIT_PROCESSING_FAILED = 3
EXIT_PROMPT_UNAVAILABLE = 4
EXIT_CAPABILITY_ERROR = 5
EXIT_PACKAGE_ERROR = 6


# ------------------------------------------------------------------
# CLI commands
# ------------------------------------------------------------------

def cmd_inspect(args: list[str]) -> int:
    """Read-only manifest + file listing."""
    if len(args) < 1:
        print("usage: ssf-ai-worker inspect <package.zip>", file=sys.stderr)
        return EXIT_USAGE

    zip_path = Path(args[0])
    if not zip_path.is_file():
        print(f"error: not found: {zip_path}", file=sys.stderr)
        return EXIT_PACKAGE_ERROR

    from .service import inspect_package
    result = inspect_package(zip_path)
    if "error" in result:
        print(f"error: {result['error']}", file=sys.stderr)
        return EXIT_PACKAGE_ERROR

    print(json.dumps(result, indent=2, ensure_ascii=False))
    return EXIT_OK


def cmd_validate(args: list[str]) -> int:
    """Full ZIP safety + manifest + file SHA-256 verification."""
    if len(args) < 1:
        print("usage: ssf-ai-worker validate <package.zip>", file=sys.stderr)
        return EXIT_USAGE

    zip_path = Path(args[0])
    if not zip_path.is_file():
        print(f"error: not found: {zip_path}", file=sys.stderr)
        return EXIT_PACKAGE_ERROR

    # Security check
    try:
        entries = validate_zip_safety(zip_path)
        print(f"[OK] ZIP structure valid, {len(entries)} files, no security issues")
    except ZipSecurityError as exc:
        print(f"[FAIL] ZIP security: {exc}", file=sys.stderr)
        return EXIT_VALIDATION_FAILED

    # Manifest + SHA-256
    import zipfile
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            manifest_raw = zf.read("manifest.json")
        manifest_data = json.loads(manifest_raw)
        manifest = PackageManifest.from_dict(manifest_data)
        print(f"[OK] Manifest: type={manifest.package_type}, "
              f"schema_v{manifest.schema_version}, "
              f"job_id={manifest.job_id[:8]}..., "
              f"source_sha256={manifest.source_sha256[:16]}...")
    except Exception as exc:
        print(f"[FAIL] Manifest parse: {exc}", file=sys.stderr)
        return EXIT_VALIDATION_FAILED

    # SHA-256 verification
    try:
        verified = verify_zip_contents(zip_path, entries)
        for ve in verified:
            print(f"[OK] {ve.path}: {ve.size} bytes, sha256={ve.sha256[:16]}...")
    except ZipSecurityError as exc:
        print(f"[FAIL] Checksum mismatch: {exc}", file=sys.stderr)
        return EXIT_VALIDATION_FAILED

    # Provider capability check
    if manifest.provider:
        caps = {c.value for c in manifest.provider.capabilities}
        print(f"[OK] Provider: {manifest.provider.provider}/{manifest.provider.model}")
        print(f"     Capabilities: {sorted(caps)}")
    else:
        print("[WARN] No provider declared in manifest")

    # Prompt check
    if manifest.prompt_id:
        try:
            spec = load_prompt(manifest.prompt_id)
            if spec.version != manifest.prompt_version:
                print(f"[FAIL] Prompt version mismatch: require v{manifest.prompt_version}, "
                      f"have v{spec.version}", file=sys.stderr)
                return EXIT_PROMPT_UNAVAILABLE
            print(f"[OK] Prompt: {manifest.prompt_id} v{spec.version}")
        except PromptError as exc:
            print(f"[FAIL] Prompt unavailable: {exc}", file=sys.stderr)
            return EXIT_PROMPT_UNAVAILABLE

    print("\n[OK] Package validation PASSED")
    return EXIT_OK


def cmd_process(args: list[str]) -> int:
    """Process an ai_job package → write ai_result package."""
    import shutil


    output_dir = Path.cwd()
    while args and args[0] == "--output-dir":
        if len(args) < 2:
            print("usage: --output-dir <dir>", file=sys.stderr)
            return EXIT_USAGE
        output_dir = Path(args[1])
        args = args[2:]

    if len(args) < 1:
        print("usage: ssf-ai-worker process <package.zip> [--output-dir DIR]",
              file=sys.stderr)
        return EXIT_USAGE

    zip_path = Path(args[0])
    if not zip_path.is_file():
        print(f"error: not found: {zip_path}", file=sys.stderr)
        return EXIT_PACKAGE_ERROR

    tmp_dir = Path(tempfile.mkdtemp(prefix="ssf_ai_worker_"))
    try:
        # ---- Validate ZIP ----
        try:
            file_entries = validate_zip_safety(zip_path)
        except ZipSecurityError as exc:
            print(f"[FAIL] ZIP security: {exc}", file=sys.stderr)
            return EXIT_VALIDATION_FAILED

        # ---- Parse manifest ----
        import zipfile
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                manifest_raw = zf.read("manifest.json")
            manifest_data = json.loads(manifest_raw)
            manifest = PackageManifest.from_dict(manifest_data)
        except Exception as exc:
            print(f"[FAIL] Manifest parse: {exc}", file=sys.stderr)
            return EXIT_PACKAGE_ERROR

        if manifest.package_type != "ai_job":
            print(f"[FAIL] Wrong package type: {manifest.package_type}", file=sys.stderr)
            return EXIT_PACKAGE_ERROR

        # ---- Verify checksums ----
        try:
            verify_zip_contents(zip_path, file_entries)
        except ZipSecurityError as exc:
            print(f"[FAIL] Checksum mismatch: {exc}", file=sys.stderr)
            return EXIT_VALIDATION_FAILED

        # ---- Extract ----
        allowed = frozenset({"manifest.json", "request.json", "requirements.json",
                             "source.json", "transcript.json", "scenes.json",
                             "candidates.json"} | {
                             e.path for e in file_entries
                             if e.path.startswith("frames/")})
        extracted = extract_package(zip_path, allowed, tmp_dir)
        print(f"[OK] Extracted {len(extracted)} files")

        # ---- Load content ----
        json.loads(extracted["request.json"].read_text())
        req_data = json.loads(extracted["requirements.json"].read_text())
        candidates_data = json.loads(extracted["candidates.json"].read_text())
        json.loads(extracted["source.json"].read_text())  # validate well-formed

        requirements = ShortRequirements.model_validate(req_data)

        # ---- Check prompt ----
        try:
            prompt_spec = load_prompt(manifest.prompt_id)
            if prompt_spec.version != manifest.prompt_version:
                print(f"[FAIL] Prompt version mismatch: require v{manifest.prompt_version}, "
                      f"have v{prompt_spec.version}", file=sys.stderr)
                return EXIT_PROMPT_UNAVAILABLE
        except PromptError as exc:
            print(f"[FAIL] Prompt unavailable: {exc}", file=sys.stderr)
            return EXIT_PROMPT_UNAVAILABLE

        # ---- Check provider + capability ----
        provider: LLMProvider | _NoOpProvider = _make_provider(manifest.provider)
        if manifest.required_pipeline_stage in ("evaluate", "narrate"):
            if isinstance(provider, _NoOpProvider):
                print("[WARN] No AI provider configured — skipping evaluation/narration")
        else:
            if isinstance(provider, _NoOpProvider):
                print("[WARN] Provider not available; skipping")

        # ---- Build candidate objects for evaluation ----
        from datetime import datetime

        from ..candidates.model import Candidate
        candidates: list[Candidate] = []
        for cd in candidates_data.get("candidates", []):
            c = Candidate(
                candidate_id=cd["candidate_id"],
                run_id=cd["run_id"],
                project_id=cd["project_id"],
                source_id=cd["source_id"],
                source_sha256=cd["source_sha256"],
                start_s=cd["start_s"],
                end_s=cd["end_s"],
                duration_s=cd["duration_s"],
                transcript_segment_ids=cd.get("transcript_segment_ids", []),
                scene_ids=cd.get("scene_ids", []),
                text=cd.get("text", ""),
                status="proposed",
                created_at=datetime.now(),
            )
            candidates.append(c)

        # ---- Evaluate ----
        print(f"Evaluating {len(candidates)} candidates...")
        outcome = None
        if isinstance(provider, _NoOpProvider):
            print("[WARN] Skipping evaluation — no provider")
        else:
            assert not isinstance(provider, _NoOpProvider)
            _prov: LLMProvider = provider
            outcome = evaluate_batch(
                candidates=candidates,
                requirements=requirements,
                provider=_prov,
                provider_model=manifest.provider.model if manifest.provider else "",
                prompt=prompt_spec,
            )

        evaluations_list: list[dict[str, Any]] = []
        if outcome is not None:
            for _cid, ev in outcome.evaluations.items():
                evaluations_list.append(ev.model_dump())
            if outcome.failures:
                for cid, reason in outcome.failures.items():
                    evaluations_list.append({
                        "candidate_id": cid,
                        "reasoning": f"evaluation failed: {reason}",
                        "recommendation": "weak",
                        "relevance_score": None,
                        "content_type_scores": {},
                        "hook_strength": None,
                        "visual_interest": None,
                        "context_completeness": None,
                        "novelty": None,
                        "narration_fit": None,
                        "confidence": None,
                        "evidence_notes": "",
                    })

        evaluations_data = {
            "evaluations": evaluations_list,
            "notes": "",
            "metadata": outcome.metadata if outcome else {},
        }

        # ---- Score-based selection ----
        scored: list[tuple[str, str, float]] = []
        for ev_data in evaluations_list:
            cid = ev_data["candidate_id"]
            rec = ev_data.get("recommendation", "weak")
            parts = [
                ev_data.get("relevance_score") or 0.0,
                ev_data.get("hook_strength") or 0.0,
                ev_data.get("context_completeness") or 0.0,
            ]
            score = sum(parts) / len(parts) if parts else 0.0
            scored.append((cid, rec, score))

        strong = sorted(
            [(c, s) for c, r, s in scored if r == "strong"],
            key=lambda x: -x[1]
        )
        worth = sorted(
            [(c, s) for c, r, s in scored if r == "worth_test"],
            key=lambda x: -x[1]
        )
        selected = strong[:3] + worth[:2]
        selected_moments_data = {
            "selected_moments": [
                {"candidate_id": cid, "score": score}
                for cid, score in selected
            ]
        }

        # ---- Narration (if provider available) ----
        narration_scripts: list[dict[str, Any]] = []
        if isinstance(provider, _NoOpProvider):
            print("[WARN] Skipping narration — no provider")
        else:
            assert not isinstance(provider, _NoOpProvider)
            __prov: LLMProvider = provider
            narrate_spec = load_prompt(NARRATE_PROMPT_PATH)
            for cd in candidates_data.get("candidates", [])[:3]:
                from datetime import datetime

                from ..candidates.model import Candidate
                c = Candidate(
                    candidate_id=cd["candidate_id"],
                    run_id=cd["run_id"],
                    project_id=cd["project_id"],
                    source_id=cd["source_id"],
                    source_sha256=cd["source_sha256"],
                    start_s=cd["start_s"],
                    end_s=cd["end_s"],
                    duration_s=cd["duration_s"],
                    transcript_segment_ids=cd.get("transcript_segment_ids", []),
                    scene_ids=cd.get("scene_ids", []),
                    text=cd.get("text", ""),
                    status="proposed",
                    created_at=datetime.now(),
                )
                n_outcome = generate_narration(
                    candidate=c,
                    requirements=requirements,
                    provider=__prov,
                    provider_model=manifest.provider.model if manifest.provider else "",
                    prompt=narrate_spec,
                )
                if n_outcome.script:
                    narration_scripts.append(n_outcome.script.model_dump(mode="json"))

        narration_data = {"scripts": narration_scripts}

        # ---- Result summary ----
        result_data = {
            "provider": manifest.provider.provider if manifest.provider else "none",
            "model": manifest.provider.model if manifest.provider else "",
            "prompt_id": manifest.prompt_id,
            "prompt_version": manifest.prompt_version,
            "evaluated_count": len(candidates),
            "evaluations_count": len(evaluations_list),
            "selected_count": len(selected),
            "narrations_count": len(narration_scripts),
            "attempts": outcome.attempts if outcome else 0,
            "metadata": outcome.metadata if outcome else {},
        }

        # ---- Provenance ----
        provenance_data = {
            "processing_completed_at": utcnow_iso(),
            "processing_status": "completed",
            "source_sha256": manifest.source_sha256,
            "job_id": manifest.job_id,
            "package_id": manifest.package_id,
            "provider": manifest.provider.provider if manifest.provider else "none",
            "model": manifest.provider.model if manifest.provider else "",
            "prompt_id": manifest.prompt_id,
            "prompt_version": manifest.prompt_version,
            "exported_at": manifest.created_at,
        }

        # ---- Write result package ----
        result_zip, result_manifest = create_ai_result_package(
            output_dir=output_dir,
            job_id=manifest.job_id,
            project_id=manifest.project_id,
            source_sha256=manifest.source_sha256,
            source_job_id=manifest.package_id,
            source_package_sha256=_zip_sha256(zip_path),
            prompt_id=manifest.prompt_id,
            prompt_version=manifest.prompt_version,
            required_stage=manifest.required_pipeline_stage,
            provider=manifest.provider,
            result_data=result_data,
            evaluations_data=evaluations_data,
            selected_moments_data=selected_moments_data,
            narration_scripts_data=narration_data,
            provenance_data=provenance_data,
            package_id=uuid.uuid4().hex,
        )

        print(f"[OK] Result package written: {result_zip.name}")
        print(f"     Size: {result_zip.stat().st_size:,} bytes")
        print(f"     SHA256: {_zip_sha256(result_zip)[:32]}...")
        print(f"     Evaluations: {len(evaluations_list)}, "
              f"Selected: {len(selected)}, "
              f"Narrations: {len(narration_scripts)}")
        return EXIT_OK

    except Exception as exc:
        print(f"[FAIL] Processing error: {type(exc).__name__}: {exc}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return EXIT_PROCESSING_FAILED
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def cmd_status(args: list[str]) -> int:
    """Quick status check for a package."""
    if len(args) < 1:
        print("usage: ssf-ai-worker status <package.zip>", file=sys.stderr)
        return EXIT_USAGE

    zip_path = Path(args[0])
    if not zip_path.is_file():
        print(f"error: not found: {zip_path}", file=sys.stderr)
        return EXIT_PACKAGE_ERROR

    import zipfile
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            manifest_raw = zf.read("manifest.json")
        manifest = PackageManifest.from_dict(json.loads(manifest_raw))

        print(f"Type:        {manifest.package_type}")
        print(f"Schema:      v{manifest.schema_version}")
        print(f"Job ID:       {manifest.job_id[:16]}...")
        print(f"Project:      {manifest.project_id}")
        print(f"Source:       {manifest.source_sha256[:32]}...")
        print(f"Created:      {manifest.created_at}")
        print(f"Stage:        {manifest.required_pipeline_stage}")
        print(f"Prompt:       {manifest.prompt_id} v{manifest.prompt_version}")
        print(f"Provider:     {manifest.provider.provider if manifest.provider else 'none'}/"
              f"{manifest.provider.model if manifest.provider else ''}")
        print(f"Files:        {len(manifest.files)}")
        print(f"Total size:   {manifest.total_size:,} bytes")
        return EXIT_OK
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_PACKAGE_ERROR


# ------------------------------------------------------------------
# Provider helpers
# ------------------------------------------------------------------

class _NoOpProvider:
    """Used when no provider is configured — raises on any call."""
    name = "none"

    def complete(self, system: str, user: str) -> str:
        raise RuntimeError("no AI provider configured (SSF_AI_PROVIDER=none)")


def _make_provider(provider_info: ProviderInfo | None) -> LLMProvider | _NoOpProvider:
    """Build a provider from the package's declared config + local env."""
    from ..config import get_settings

    settings = get_settings()
    key = str(settings.ai_api_key.get_secret_value()) if settings.ai_api_key else None

    if provider_info is None:
        prov = make_provider(settings.ai_provider, model=settings.ai_model,
                           base_url=settings.ai_base_url,
                           api_key=key)
        if prov is None:
            return _NoOpProvider()
        return prov

    prov = make_provider(
        provider_info.provider,
        model=provider_info.model,
        base_url=provider_info.base_url or settings.ai_base_url,
        api_key=key,
    )
    if prov is None:
        return _NoOpProvider()
    return prov


def _zip_sha256(path: Path) -> str:
    """SHA-256 of a ZIP file."""
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------
# Entry point
# ------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]

    if not argv:
        print("ssf-ai-worker: offline AI processing CLI for Computer B")
        print("commands: inspect | validate | process | status")
        print("run 'ssf-ai-worker <command> -h' for help")
        return EXIT_OK

    cmd = argv[0]
    args = argv[1:]

    if cmd == "inspect":
        return cmd_inspect(args)
    elif cmd == "validate":
        return cmd_validate(args)
    elif cmd == "process":
        return cmd_process(args)
    elif cmd == "status":
        return cmd_status(args)
    elif cmd in ("-h", "--help", "help"):
        print("ssf-ai-worker: offline AI processing CLI for Computer B")
        print()
        print("Commands:")
        print("  inspect <pkg.zip>       Show manifest and file listing")
        print("  validate <pkg.zip>      Full security + checksum verification")
        print("  process <pkg.zip>       Process job → write result package")
        print("  status <pkg.zip>        Quick manifest summary")
        print()
        print("Environment (Computer B):")
        print("  SSF_AI_PROVIDER        ollama|openai-compatible|gemini|mock|none")
        print("  SSF_AI_MODEL           Model name")
        print("  SSF_AI_BASE_URL        API base URL (ollama/openai-compatible)")
        print("  SSF_AI_API_KEY         API key (optional)")
        return EXIT_OK
    else:
        print(f"unknown command: {cmd!r}", file=sys.stderr)
        print("run 'ssf-ai-worker --help' for usage", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
