"""Background assembly of a reviewed Core compilation into one Short."""

from __future__ import annotations

import asyncio
import contextlib
import tempfile
from pathlib import Path

from ..ai.routing import AITask
from ..ai.schemas import extract_json_object
from ..audio.bgm_library import BGMLibrary
from ..audio.bgm_selector import infer_mood, resolve_bgm_track
from ..config import Settings
from ..db.database import Database
from ..db.repos import CandidateRepository, ShortRepository, SourceVideoRepository
from ..jobs.queue import JobQueue
from ..jobs.runner import JobCancelledError, PipelineRunner
from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegService
from ..models import Job
from ..render.core import CoreMoment, render_core
from ..review.model import initial_review
from ..storage.layout import StorageLayout
from .service import CoreRepository
from .style import CoreStyle
from .voice import convert_core_moment, dub_core_moment

log = get_logger("core.worker")


class CoreRunner(PipelineRunner):
    def __init__(
        self, db: Database, storage: StorageLayout, media: FFmpegService,
        settings: Settings | None = None,
    ) -> None:
        self.db, self.storage, self.media = db, storage, media
        self.settings = settings

    async def run(self, job: Job, queue: JobQueue) -> None:
        if job.type == "core.bgm":
            await asyncio.to_thread(self._select_bgm, job, queue)
        else:
            await asyncio.to_thread(self._render, job, queue)

    def _select_bgm(self, job: Job, queue: JobQueue) -> None:
        repo = CoreRepository(self.db)
        shorts = ShortRepository(self.db)
        short_id = job.input["short_id"]
        compilation_id = job.input["compilation_id"]
        compilation = repo.get(compilation_id)
        if not compilation or compilation["short_id"] != short_id:
            queue.fail(job.id, "compilation missing or changed")
            return
        try:
            if queue.is_cancelled(job.id):
                raise JobCancelledError("bgm selection cancelled")
            style = CoreStyle.model_validate(compilation["style"])
            moment_summaries: list[dict] = []
            for idx, item in enumerate(compilation["moments"], start=1):
                cand = CandidateRepository(self.db).get(item["candidate_id"])
                if not cand:
                    continue
                ev = cand.ai_evaluation or {}
                moment_summaries.append({
                    "index": idx,
                    "duration_s": round(item["end_s"] - item["start_s"], 1),
                    "text": (cand.text or "").strip(),
                    "reasoning": str(ev.get("reasoning") or ev.get("hook_rationale") or "").strip(),
                    "ai_evaluation": ev,
                })

            want_bgm = (style.bgm_track or "").strip().lower() == "auto" and style.bgm_volume > 0.0
            want_label = bool(style.ai_label)
            selection = choose_bgm_for_moments(
                label=compilation["label"],
                moment_summaries=moment_summaries,
                settings=self.settings,
                want_bgm=want_bgm,
                want_label=want_label,
            )
            if selection is not None:
                updated_style = (
                    style.model_copy(update={"bgm_track": selection["track_id"]})
                    if want_bgm and selection.get("track_id")
                    else None
                )
                updated_label = (
                    selection["label"]
                    if want_label and selection.get("label")
                    else None
                )
                repo.save_ai_selections(
                    compilation_id, style=updated_style, label=updated_label,
                )

            if queue.is_cancelled(job.id):
                raise JobCancelledError("bgm selection cancelled")
            queue.complete(job.id, selection or {"track_id": "none", "source": "empty_library"})

            short = shorts.get(short_id)
            if short is not None:
                with contextlib.suppress(ValueError):
                    queue.enqueue(
                        "core.render",
                        {"compilation_id": compilation_id, "short_id": short_id},
                        project_id=compilation["project_id"],
                        source_id=short["source_id"],
                        idempotency_key=f"core:{compilation_id}:render",
                        max_attempts=2,
                    )
        except JobCancelledError:
            repo.set_state(compilation_id, "cancelled")
            shorts.set_status(short_id, "cancelled")
            queue.finalize_cancelled(job.id)
        except Exception as exc:
            queue.fail(job.id, f"Core BGM selection failed: {type(exc).__name__}: {exc}")
            failed = queue.get_job(job.id)
            if failed and failed.status.value == "FAILED":
                repo.set_state(compilation_id, "failed", error=str(exc)[:500])
                if (short := shorts.get(short_id)) and short["status"] not in ("completed", "failed"):
                    shorts.set_status(short_id, "failed", str(exc)[:500])

    def _render(self, job: Job, queue: JobQueue) -> None:
        repo = CoreRepository(self.db)
        shorts = ShortRepository(self.db)
        short_id = job.input["short_id"]
        compilation_id = job.input["compilation_id"]
        compilation = repo.get(compilation_id)
        if not compilation or compilation["short_id"] != short_id:
            queue.fail(job.id, "compilation missing or changed")
            return
        path = (self.storage.project_paths(compilation["project_id"]).renders
                / f"core-{short_id}.mp4")
        try:
            if queue.is_cancelled(job.id):
                raise JobCancelledError("render cancelled")
            moments = []
            moment_texts: list[str] = []
            first_eval: dict | None = None
            for item in compilation["moments"]:
                candidate = CandidateRepository(self.db).get(item["candidate_id"])
                if not candidate or candidate.run_id not in compilation["run_ids"]:
                    raise ValueError("candidate is no longer available")
                source = SourceVideoRepository(self.db).get(candidate.source_id)
                if not source or source.project_id != compilation["project_id"]:
                    raise ValueError("source is no longer available")
                moments.append(CoreMoment(
                    Path(source.storage_path), item["start_s"], item["end_s"]
                ))
                moment_texts.append(candidate.text or "")
                if first_eval is None and candidate.ai_evaluation:
                    first_eval = candidate.ai_evaluation
            path.parent.mkdir(parents=True, exist_ok=True)
            cue = self.storage.media_root / "transitions" / "core-buzz.wav"
            logo = (Path(self.settings.branding_dir) / "logo.png") if self.settings else None
            style = CoreStyle.model_validate(compilation["style"])
            short = shorts.get(short_id)
            assert short is not None
            source_language = (short.get("requirements") or {}).get("language", "en")
            self.storage.temp_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="ssf-core-", dir=self.storage.temp_dir) as tmp:
                if style.voice == "caleb":
                    if self.settings is None:
                        raise ValueError("Core voice settings are unavailable")
                    converted_moments = []
                    for index, moment in enumerate(moments):
                        if queue.is_cancelled(job.id):
                            raise JobCancelledError("render cancelled")
                        audio = Path(tmp) / f"moment-{index}.wav"
                        convert_core_moment(
                            self.media, moment, audio,
                            self.storage.media_root / "voices" / "caleb",
                            self.settings.core_rvc_python,
                        )
                        converted_moments.append(CoreMoment(
                            moment.source, moment.start_s, moment.end_s, audio,
                        ))
                    moments = converted_moments
                elif style.voice == "dub":
                    if self.settings is None:
                        raise ValueError("Core voice settings are unavailable")
                    dubbed_moments = []
                    for index, moment in enumerate(moments):
                        if queue.is_cancelled(job.id):
                            raise JobCancelledError("render cancelled")
                        audio = Path(tmp) / f"moment-{index}.wav"
                        dub_core_moment(
                            self.media,
                            moment,
                            audio,
                            transcript_text=moment_texts[index],
                            source_language=source_language,
                            output_language=style.output_language,
                            tts_voice=style.tts_voice,
                            settings=self.settings,
                        )
                        dubbed_moments.append(CoreMoment(
                            moment.source, moment.start_s, moment.end_s, audio,
                        ))
                    moments = dubbed_moments
                bgm_path = _resolve_core_bgm(
                    style,
                    label=compilation["label"],
                    moment_texts=moment_texts,
                    ai_evaluation=first_eval,
                )
                render_core(
                    self.media, moments, compilation["label"], path,
                    cue_path=cue if cue.is_file() else None,
                    style=style, logo_path=logo, bgm_path=bgm_path,
                )
            if queue.is_cancelled(job.id):
                raise JobCancelledError("render cancelled")
            info = self.media.probe(path)
            if not info.video or not info.audio or not info.duration_s:
                raise ValueError("rendered output is invalid")
            shorts.set_stage_output(
                short_id, output_path=str(path),
                meta={"core_compilation_id": compilation_id,
                      "validation": {"duration_s": info.duration_s,
                                     "dimensions": f"{info.video.width}x{info.video.height}",
                                     "audio_codec": info.audio.codec},
                      "review": initial_review(short["updated_at"]).to_mapping()},
            )
            shorts.set_status(short_id, "validating")
            shorts.set_status(short_id, "completed")
            repo.set_state(compilation_id, "completed")
            queue.complete(job.id, {"short_id": short_id, "output_path": str(path)})
            try:
                self._enqueue_sidecars(job, queue, compilation)
            except Exception:  # noqa: BLE001 — a sidecar failure cannot delete the completed video
                log.exception("could not enqueue Core finishing jobs for %s", short_id)
        except JobCancelledError:
            path.unlink(missing_ok=True)
            repo.set_state(compilation_id, "cancelled")
            shorts.set_status(short_id, "cancelled")
            queue.finalize_cancelled(job.id)
        except Exception as exc:
            path.unlink(missing_ok=True)
            queue.fail(job.id, f"Core render failed: {type(exc).__name__}: {exc}")
            failed = queue.get_job(job.id)
            if failed and failed.status.value == "FAILED":
                repo.set_state(compilation_id, "failed", error=str(exc)[:500])
                if (short := shorts.get(short_id)) and short["status"] not in (
                    "completed", "failed"
                ):
                    shorts.set_status(short_id, "failed", str(exc)[:500])

    def _enqueue_sidecars(self, job: Job, queue: JobQueue, compilation: dict) -> None:
        if self.settings is None:
            return
        short = ShortRepository(self.db).get(job.input["short_id"])
        if short is None:
            return
        for stage, enabled in (("thumbnail", True),
                               ("metadata", self.settings.ai_provider not in ("none", ""))):
            if not enabled:
                continue
            with contextlib.suppress(ValueError):
                queue.enqueue(
                    stage, {"short_id": job.input["short_id"]},
                    project_id=compilation["project_id"],
                    source_id=short["source_id"],
                    idempotency_key=f"short:{job.input['short_id']}:{stage}", max_attempts=2,
                )


def _resolve_core_bgm(
    style: CoreStyle,
    *,
    label: str,
    moment_texts: list[str],
    ai_evaluation: dict | None = None,
) -> Path | None:
    """Resolve Core BGM track from CoreStyle, falling back to curated mood match for auto."""
    spec = (style.bgm_track or "").strip()
    if not spec or spec.lower() in ("none", "mute", "off") or style.bgm_volume <= 0.0:
        return None
    library = BGMLibrary()
    candidate_data = {
        "text": " ".join(t for t in moment_texts if t),
        "ai_evaluation": ai_evaluation or {},
    }
    bgm_path, _ = resolve_bgm_track(
        spec,
        tone=label,
        candidate_data=candidate_data,
        library=library,
    )
    if bgm_path is not None:
        return bgm_path
    if spec.lower() == "auto":
        mood = infer_mood(tone=label, candidate_data=candidate_data)
        tracks = library.list_tracks()
        match = next((t for t in tracks if t.get("mood") == mood), None) or (
            tracks[0] if tracks else None
        )
        if match:
            return library.ensure_track_available(match["id"])
    return None


def _clean_core_label(raw: object) -> str:
    """Collapse an AI label into a single-line string (<= 30 chars, preserving case & emojis)."""
    text = " ".join(str(raw or "").split()).strip()
    return text[:30].strip()


def choose_bgm_for_moments(
    *,
    label: str,
    moment_summaries: list[dict],
    settings: Settings | None = None,
    library: BGMLibrary | None = None,
    want_bgm: bool = True,
    want_label: bool = False,
) -> dict | None:
    """Use one AI call (with mood-inference fallback) to choose BGM and/or Core label."""
    tracks = (library or BGMLibrary()).list_tracks() if want_bgm else []
    if want_bgm and not tracks and not want_label:
        return None
    by_id = {t["id"]: t for t in tracks}
    combined_text = " ".join(m.get("text", "") for m in moment_summaries if m.get("text"))
    first_eval = next((m.get("ai_evaluation") for m in moment_summaries if m.get("ai_evaluation")), {})

    if settings is not None and settings.ai_provider not in ("none", ""):
        try:
            router_inst = settings.build_router()
            routing = router_inst.route(AITask.TEXT_EVALUATION)
            if routing.selected is not None:
                llm = router_inst._registry.llm_providers.get(routing.selected.provider)
                if llm is not None:
                    moments_lines = "\n".join(
                        f"- Moment {m.get('index', i + 1)} ({m.get('duration_s', '?')}s): "
                        f"dialogue={m.get('text') or '(none)'} | notes={m.get('reasoning') or '(none)'}"
                        for i, m in enumerate(moment_summaries)
                    )
                    json_fields: list[str] = []
                    if want_bgm and tracks:
                        json_fields.extend(['"track_id": "..."', '"reason": "..."'])
                    if want_label:
                        json_fields.append('"label": "..."')
                    label_rule = (
                        " For label, write a catchy, relatable overlay title in Title Case (NOT ALL CAPS) "
                        "(max 30 chars, no newlines, include 1 fitting emoji, e.g. 'Wait Till The End 💀') "
                        "that captures the comedic vibe of these moments without copying raw dialogue verbatim."
                        if want_label else ""
                    )
                    system_prompt = (
                        "You are a video editor for compiled YouTube Shorts. "
                        "Analyze the discovered moments below."
                        f"{label_rule} "
                        f"Reply ONLY with JSON: {{{', '.join(json_fields)}}}."
                    )
                    catalog_section = ""
                    if want_bgm and tracks:
                        catalog_lines = "\n".join(
                            f"- {t['id']}: {t['title']} (mood={t['mood']}, intensity={t['intensity']}) — {t['description']}"
                            for t in tracks[:30]
                        )
                        catalog_section = f"\n\nAvailable tracks:\n{catalog_lines}"
                    user_prompt = (
                        f"Compilation label: {label}\n"
                        f"Discovered moments:\n{moments_lines or '(none)'}"
                        f"{catalog_section}"
                    )
                    raw = llm.complete(system_prompt, user_prompt)
                    parsed = extract_json_object(raw)
                    chosen_id = str(parsed.get("track_id") or "")
                    ai_label = _clean_core_label(parsed.get("label")) if want_label else ""
                    if (not want_bgm or chosen_id in by_id) and (not want_label or ai_label or want_bgm):
                        result: dict = {"source": "ai"}
                        if want_bgm and chosen_id in by_id:
                            chosen = by_id[chosen_id]
                            result.update({
                                "track_id": chosen["id"],
                                "title": chosen["title"],
                                "mood": chosen["mood"],
                                "reason": str(parsed.get("reason") or f"AI matched {chosen['mood']} mood."),
                            })
                        if ai_label:
                            result["label"] = ai_label
                        if result.get("track_id") or result.get("label"):
                            return result
        except Exception:  # noqa: BLE001 — fall back cleanly to deterministic mood match
            pass

    result_fb: dict = {"source": "mood_match"}
    if want_bgm and tracks:
        mood = infer_mood(tone=label, candidate_data={"text": combined_text, "ai_evaluation": first_eval})
        chosen = next(
            (t for t in tracks if t.get("mood") == mood and t.get("is_custom")),
            None,
        ) or next(
            (t for t in tracks if t.get("mood") == mood),
            tracks[0],
        )
        result_fb.update({
            "track_id": chosen["id"],
            "title": chosen["title"],
            "mood": chosen["mood"],
            "reason": f"Matched '{chosen['mood']}' mood from discovered moments.",
        })
    if want_label:
        cleaned_fallback = _clean_core_label(label) or "CORE :"
        result_fb["label"] = cleaned_fallback
    return result_fb if (result_fb.get("track_id") or result_fb.get("label")) else None
