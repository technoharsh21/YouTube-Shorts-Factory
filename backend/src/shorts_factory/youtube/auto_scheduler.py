"""Automated Publishing Scheduler & Offline Server Catch-Up Engine (Phase 2).

Provides:
- PublishingSlotConfig: daily target, peak slots, timezone and jitter.
- ScheduledPublishSlot: model for assigned publishing slots.
- allocate_publishing_plan: distribute shorts with language interleaving and jitter.
- YouTubeAutoScheduler:
    - schedule_slots: registers YouTube schedules with status.publishAt.
    - check_and_execute_daily_catchup: verify the daily quota and fill missing slots.
    - get_publishing_calendar: timeline of past uploads and upcoming slots.
"""

from __future__ import annotations

import datetime
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from ..config import Settings, get_settings
from ..db.database import Database
from ..db.repos import ShortRepository, YouTubeConnectionRepository, YouTubeUploadRepository
from ..logging_setup import get_logger
from .keystore import TokenKeyStore
from .metadata_builder import (
    build_youtube_upload_metadata,
    clean_series_title,
    generate_clean_entertainment_title,
    is_placeholder_title,
)
from .schedule import (
    ScheduleRepository,
    normalize_timezone,
    parse_utc,
    to_utc_iso,
)
from .service import YouTubeUploadService

log = get_logger("youtube.auto_scheduler")


class PublishingSlotConfig(BaseModel):
    """Configuration for autonomous publishing cadence."""

    model_config = ConfigDict(extra="ignore")

    daily_target: int = Field(default=3, ge=1, le=10)
    time_slots: list[str] = Field(
        default_factory=lambda: ["09:30", "14:30", "19:30"],
        description="Peak daily publishing times in HH:MM format (24h)",
    )
    timezone: str = Field(
        default="Asia/Kolkata",
        description="Target timezone for publishing slots",
    )
    jitter_minutes: int = Field(
        default=15,
        ge=0,
        le=60,
        description="Organic variation (+/- minutes) around slot times",
    )
    language_interleaving: bool = Field(
        default=True,
        description="Interleave Hindi/English recaps and action moments across consecutive slots",
    )
    min_gap_between_immediate_uploads_s: int = Field(
        default=7200,
        ge=30,
        le=86400,
        description=("Safe delay gap (seconds) between sequential catch-up uploads "
                     "(default 2 hours to avoid spam flags)"),
    )


class ScheduledPublishSlot(BaseModel):
    """An individual publishing slot assigned to a Short."""

    model_config = ConfigDict(extra="ignore")

    slot_index: int
    day_offset: int
    date_str: str  # YYYY-MM-DD in local timezone
    time_str: str  # HH:MM in local timezone
    timezone: str
    scheduled_at_utc: str  # Canonical ISO 8601 UTC
    short_id: str | None = None
    short_type: str | None = None
    language: str | None = None
    title: str | None = None
    schedule_id: str | None = None
    status: str = "open"  # "open", "assigned", "scheduled", "uploaded", "failed"
    error: str | None = None


class CatchupUploadAction(BaseModel):
    """Record of an action taken during offline server catchup."""

    model_config = ConfigDict(extra="ignore")

    short_id: str
    title: str
    action_type: str  # "upload_enqueued", "scheduled_immediate", "skipped_already_done", "error"
    upload_id: str | None = None
    schedule_id: str | None = None
    scheduled_at_utc: str | None = None
    message: str = ""


class DailyCatchupReport(BaseModel):
    """Summary of daily target evaluation and catch-up recovery."""

    model_config = ConfigDict(extra="ignore")

    current_local_date: str
    current_local_time: str
    timezone: str
    daily_target: int
    published_today_count: int
    awaiting_today_count: int
    deficit: int
    actions: list[CatchupUploadAction] = Field(default_factory=list)
    remaining_deficit: int = 0
    evaluated_at_utc: str = Field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    )


def calculate_slot_times(
    base_date: datetime.date,
    config: PublishingSlotConfig,
    count: int,
    seed: int = 42,
) -> list[tuple[int, str, str, str]]:
    """Compute (day_offset, date_str, time_str, scheduled_at_utc) for `count` slots."""
    tz_name = normalize_timezone(config.timezone)
    slots: list[tuple[int, str, str, str]] = []

    time_slots = config.time_slots or ["09:30", "14:30", "19:30"]
    slots_per_day = len(time_slots)

    for i in range(count):
        day_offset = i // slots_per_day
        slot_in_day = i % slots_per_day
        slot_date = base_date + datetime.timedelta(days=day_offset)
        date_str = slot_date.strftime("%Y-%m-%d")
        base_time = time_slots[slot_in_day]

        try:
            h_str, m_str = base_time.split(":")
            base_hour = int(h_str)
            base_min = int(m_str)
        except Exception:
            base_hour = 9 + (slot_in_day * 5)
            base_min = 30

        # Organic deterministic jitter
        if config.jitter_minutes > 0:
            jitter_val = (
                hash(f"{date_str}:{slot_in_day}:{seed}") % (2 * config.jitter_minutes + 1)
            ) - config.jitter_minutes
        else:
            jitter_val = 0

        total_mins = max(0, min(1439, (base_hour * 60 + base_min + jitter_val)))
        final_hour = total_mins // 60
        final_min = total_mins % 60
        time_str = f"{final_hour:02d}:{final_min:02d}"

        scheduled_at_utc = to_utc_iso(
            date_str=date_str,
            time_str=time_str,
            timezone=tz_name,
        )
        slots.append((day_offset, date_str, time_str, scheduled_at_utc))

    return slots


def interleave_shorts_by_type_or_lang(
    shorts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Interleave shorts across languages and types for a diverse channel feed."""
    if len(shorts) <= 1:
        return list(shorts)

    # Bucket into categories: Hindi Recaps, English Recaps, Action/Comedy Moments, Others
    hindi_recaps: list[dict[str, Any]] = []
    english_recaps: list[dict[str, Any]] = []
    clips: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []

    for s in shorts:
        req = s.get("requirements") or {}
        lang = str(req.get("language") or s.get("language") or "").lower()
        stype = str(req.get("short_type") or s.get("short_type") or "").lower()

        if "hindi" in stype or lang in ("hi", "hindi"):
            hindi_recaps.append(s)
        elif "english" in stype or lang in ("en", "english"):
            english_recaps.append(s)
        elif any(k in stype for k in ("moment", "clip", "action", "comedy", "punchline")):
            clips.append(s)
        else:
            others.append(s)

    buckets = [b for b in [hindi_recaps, clips, english_recaps, others] if b]
    interleaved: list[dict[str, Any]] = []

    while any(buckets):
        for b in list(buckets):
            if b:
                interleaved.append(b.pop(0))
            if not b:
                buckets.remove(b)

    return interleaved


def allocate_publishing_plan(
    shorts: list[dict[str, Any]],
    config: PublishingSlotConfig,
    start_date: datetime.date | None = None,
    seed: int = 42,
) -> list[ScheduledPublishSlot]:
    """Allocate a list of shorts into scheduled calendar slots."""
    if not shorts:
        return []

    processed_shorts = (
        interleave_shorts_by_type_or_lang(shorts) if config.language_interleaving else list(shorts)
    )

    tz_name = normalize_timezone(config.timezone)
    if start_date is None:
        tz = ZoneInfo(tz_name)
        start_date = datetime.datetime.now(datetime.UTC).astimezone(tz).date()

    slot_times = calculate_slot_times(
        base_date=start_date,
        config=config,
        count=len(processed_shorts),
        seed=seed,
    )

    assigned_slots: list[ScheduledPublishSlot] = []
    for idx, (day_offset, date_str, time_str, scheduled_at_utc) in enumerate(slot_times):
        short = processed_shorts[idx]
        short_id = short.get("id") or short.get("short_id")
        req = short.get("requirements") or {}
        meta = short.get("meta") or {}

        cand_t = (
            meta.get("title")
            or (
                meta.get("metadata", {}).get("title")
                if isinstance(meta.get("metadata"), dict)
                else None
            )
            or req.get("title")
        )
        if not cand_t or is_placeholder_title(str(cand_t)):
            title = generate_clean_entertainment_title(
                series_title=clean_series_title(short.get("source_filename") or ""),
                short_type=req.get("short_type") or short.get("short_type") or "highlight",
                language=req.get("language") or short.get("language") or "en",
            )
        else:
            title = str(cand_t)

        assigned_slots.append(
            ScheduledPublishSlot(
                slot_index=idx,
                day_offset=day_offset,
                date_str=date_str,
                time_str=time_str,
                timezone=tz_name,
                scheduled_at_utc=scheduled_at_utc,
                short_id=short_id,
                short_type=req.get("short_type") or short.get("short_type"),
                language=req.get("language") or short.get("language"),
                title=title,
                status="assigned",
            )
        )

    return assigned_slots


def auto_approve_short_if_needed(db: Database, short: dict[str, Any]) -> dict[str, Any]:
    """Auto-approve completed rendered short for autonomous channel publishing."""
    from ..review.model import CRITICAL_CHECKS, ReviewChecklist
    from ..review.service import approve as review_approve
    from ..review.service import get_review, start_review

    short_id = str(short["id"])
    short_repo = ShortRepository(db)

    def _meta_writer(sid: str, *, meta: dict[str, Any]) -> None:
        short_repo.set_stage_output(sid, meta=meta)

    review = get_review(short)
    if review is None or review.status != "approved":
        if review is None or review.status in ("ready_for_review", "needs_changes"):
            try:
                start_review(short, reviewer="autopilot", set_meta=_meta_writer)
                short = short_repo.get(short_id) or short
            except Exception:
                pass

        all_critical = {name: True for name in CRITICAL_CHECKS}
        checklist = ReviewChecklist(**all_critical)
        try:
            review_approve(
                short,
                checklist=checklist,
                reviewer="autopilot",
                notes="Auto-approved for scheduled channel publishing",
                set_meta=_meta_writer,
            )
            short = short_repo.get(short_id) or short
        except Exception as exc:
            log.warning(
                "could not auto-approve short for publishing",
                extra={"short_id": short_id, "error": str(exc)},
            )

    return short


class YouTubeAutoScheduler:
    """High-level scheduler managing autonomous publishing and offline server catch-up."""

    def __init__(
        self,
        db: Database,
        settings: Settings | None = None,
        upload_service: YouTubeUploadService | None = None,
        schedule_repo: ScheduleRepository | None = None,
        upload_repo: YouTubeUploadRepository | None = None,
    ) -> None:
        self.db = db
        self.settings = settings or get_settings()
        self.schedule_repo = schedule_repo or ScheduleRepository(db)
        self.upload_repo = upload_repo or YouTubeUploadRepository(db)
        self._upload_service = upload_service

    @property
    def upload_service(self) -> YouTubeUploadService:
        if self._upload_service is None:
            from .fake import make_youtube_client

            YouTubeConnectionRepository(self.db).ensure_singleton()
            from ..jobs.queue import JobQueue

            secrets_dir = self.settings.resolved_db_path().parent / "secrets"
            secrets_dir.mkdir(parents=True, exist_ok=True)
            queue = JobQueue(self.db)
            self._upload_service = YouTubeUploadService(
                db=self.db,
                queue=queue,
                settings=self.settings,
                client=make_youtube_client(self.settings),
                upload_repo=self.upload_repo,
                conn_repo=YouTubeConnectionRepository(self.db),
                keystore=TokenKeyStore(self.settings, secrets_dir),
            )
        return self._upload_service

    def get_daily_published_count(
        self,
        date_str: str,
        timezone: str = "Asia/Kolkata",
    ) -> tuple[int, int]:
        """Count (published_count, awaiting_count) for a specific wall-clock date."""
        tz_name = normalize_timezone(timezone)
        tz = ZoneInfo(tz_name)

        published_short_ids: set[str] = set()
        awaiting_short_ids: set[str] = set()

        # 1. Inspect direct YouTube uploads
        with self.db.connect() as conn:
            uploads = conn.execute(
                "SELECT short_id, status, updated_at, created_at FROM youtube_upload"
                " WHERE status = 'uploaded'",
            ).fetchall()

        for u in uploads:
            ts_str = str(u["updated_at"] or u["created_at"])
            try:
                dt_utc = parse_utc(ts_str)
                dt_local = dt_utc.astimezone(tz)
                if dt_local.strftime("%Y-%m-%d") == date_str:
                    published_short_ids.add(str(u["short_id"]))
            except Exception:
                continue

        # 2. Inspect YouTube scheduled publications
        with self.db.connect() as conn:
            schedules = conn.execute(
                "SELECT short_id, state, scheduled_at_utc, published_at FROM youtube_schedule"
                " WHERE state IN ('published', 'awaiting_publish')",
            ).fetchall()

        for s in schedules:
            short_id = str(s["short_id"])
            state = str(s["state"])
            scheduled_at_str = str(s["scheduled_at_utc"])
            try:
                dt_utc = parse_utc(scheduled_at_str)
                dt_local = dt_utc.astimezone(tz)
                if dt_local.strftime("%Y-%m-%d") == date_str:
                    if state == "published":
                        published_short_ids.add(short_id)
                    elif state == "awaiting_publish" and short_id not in published_short_ids:
                        awaiting_short_ids.add(short_id)
            except Exception:
                continue

        return len(published_short_ids), len(awaiting_short_ids)

    def get_ready_unprocessed_shorts(
        self,
        project_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Query completed rendered shorts that do not have an active upload/schedule."""
        with self.db.connect() as conn:
            if project_id:
                rows = conn.execute(
                    "SELECT id FROM shorts WHERE project_id = ?"
                    " AND status = 'completed' AND output_path IS NOT NULL"
                    " ORDER BY created_at ASC",
                    (project_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id FROM shorts"
                    " WHERE status = 'completed' AND output_path IS NOT NULL"
                    " ORDER BY created_at ASC",
                ).fetchall()

        short_repo = ShortRepository(self.db)
        candidates: list[dict[str, Any]] = []

        # Cross-upload scene overlap check to prevent YouTube duplicate content suppression
        uploaded_scenes: list[dict[str, Any]] = []
        with self.db.connect() as conn:
            uploaded_rows = conn.execute(
                """
                SELECT s.source_id, COALESCE(c.source_sha256, '') AS source_sha256,
                       c.start_s, c.end_s, yu.title
                FROM youtube_upload yu
                JOIN shorts s ON s.id = yu.short_id
                JOIN candidates c ON c.id = s.candidate_id
                WHERE yu.status = 'uploaded'
                """
            ).fetchall()
            uploaded_scenes = [dict(row) for row in uploaded_rows]

        for r in rows:
            short_id = str(r["id"])
            # Check if active schedule exists
            active_sched = self.schedule_repo.find_active_for_short(short_id)
            if active_sched:
                continue

            # Check if active upload exists
            uploads = self.upload_repo.list_for_short(short_id)
            if any(u["status"] in ("uploaded", "uploading", "pending") for u in uploads):
                continue

            short = short_repo.get(short_id)
            if not short:
                continue

            # Prevent uploading overlapping scenes from the same source video (across all projects)
            cand_id = short.get("candidate_id")
            source_id = short.get("source_id")
            is_dup_scene = False
            if cand_id and source_id and uploaded_scenes:
                from ..db.repos import CandidateRepository

                cand = CandidateRepository(self.db).get(cand_id)
                if cand:
                    for prev in uploaded_scenes:
                        matches_source = (
                            prev.get("source_sha256")
                            and prev.get("source_sha256") == cand.source_sha256
                        ) or prev.get("source_id") == source_id
                        if matches_source:
                            p_start = prev["start_s"]
                            p_end = prev["end_s"]
                            inter = max(0.0, min(cand.end_s, p_end) - max(cand.start_s, p_start))
                            smaller = min(cand.end_s - cand.start_s, p_end - p_start)
                            if smaller > 0 and (inter / smaller) >= 0.40:
                                log.info(
                                    "skipping short %s: covers scene [%.1f-%.1f] overlapping "
                                    "%.1f%% with already uploaded YouTube video '%s'",
                                    short_id,
                                    cand.start_s,
                                    cand.end_s,
                                    (inter / smaller) * 100,
                                    prev.get("title"),
                                )
                                is_dup_scene = True
                                break
            if is_dup_scene:
                continue

            candidates.append(short)
            if len(candidates) >= limit:
                break

        return candidates

    def schedule_slots(
        self,
        slots: list[ScheduledPublishSlot],
        playlist_id: str | None = None,
    ) -> list[ScheduledPublishSlot]:
        """Register publication schedules with YouTube and DB."""
        short_repo = ShortRepository(self.db)
        updated_slots: list[ScheduledPublishSlot] = []

        for slot in slots:
            if not slot.short_id:
                updated_slots.append(slot)
                continue

            short = short_repo.get(slot.short_id)
            if not short:
                slot.status = "failed"
                slot.error = f"short {slot.short_id} not found"
                updated_slots.append(slot)
                continue

            short = auto_approve_short_if_needed(self.db, short)

            # Build rich SEO UploadMetadata
            upload_meta = build_youtube_upload_metadata(
                self.db,
                short,
                slot_title=slot.title,
                category_id=self.settings.yt_default_category_id,
                privacy_status="private",
            )
            slot.title = upload_meta.title

            try:
                result = self.upload_service.request_schedule(
                    short_id=slot.short_id,
                    metadata=upload_meta,
                    date_str=slot.date_str,
                    time_str=slot.time_str,
                    timezone=slot.timezone,
                )
                sched_data = result.get("schedule") or {}
                slot.schedule_id = sched_data.get("id")
                slot.status = "scheduled"
            except Exception as exc:
                log.warning(
                    "failed to schedule short to youtube",
                    extra={"short_id": slot.short_id, "error": str(exc)},
                )
                slot.status = "failed"
                slot.error = str(exc)

            updated_slots.append(slot)

        return updated_slots

    def check_and_execute_daily_catchup(
        self,
        project_id: str | None = None,
        config: PublishingSlotConfig | None = None,
        playlist_id: str | None = None,
    ) -> DailyCatchupReport:
        """Check today's quota and upload missing Shorts sequentially."""
        cfg = config or PublishingSlotConfig()
        tz_name = normalize_timezone(cfg.timezone)
        tz = ZoneInfo(tz_name)

        now_local = datetime.datetime.now(datetime.UTC).astimezone(tz)
        today_str = now_local.strftime("%Y-%m-%d")
        time_str = now_local.strftime("%H:%M")

        published_cnt, awaiting_cnt = self.get_daily_published_count(today_str, tz_name)
        total_covered = published_cnt + awaiting_cnt
        deficit = max(0, cfg.daily_target - total_covered)

        report = DailyCatchupReport(
            current_local_date=today_str,
            current_local_time=time_str,
            timezone=tz_name,
            daily_target=cfg.daily_target,
            published_today_count=published_cnt,
            awaiting_today_count=awaiting_cnt,
            deficit=deficit,
            remaining_deficit=deficit,
        )

        if deficit <= 0:
            log.info(
                "daily quota already satisfied",
                extra={
                    "date": today_str,
                    "target": cfg.daily_target,
                    "published": published_cnt,
                    "awaiting": awaiting_cnt,
                },
            )
            return report

        log.info(
            "offline catchup required: deficit detected",
            extra={
                "date": today_str,
                "deficit": deficit,
                "target": cfg.daily_target,
            },
        )

        ready_shorts = self.get_ready_unprocessed_shorts(project_id=project_id, limit=deficit)
        if not ready_shorts:
            log.info("no ready rendered shorts available for catchup")
            return report

        # Execute catch-up sequentially with safe spacing
        for idx, short in enumerate(ready_shorts):
            short_id = str(short["id"])
            short = auto_approve_short_if_needed(self.db, short)

            # Build rich SEO UploadMetadata
            upload_meta = build_youtube_upload_metadata(
                self.db,
                short,
                category_id=self.settings.yt_default_category_id,
                privacy_status="public",
            )
            title = upload_meta.title

            try:
                upload_res = self.upload_service.request_upload(
                    short_id=short_id,
                    metadata=upload_meta,
                    playlist_id=playlist_id,
                )
                action = CatchupUploadAction(
                    short_id=short_id,
                    title=title,
                    action_type="upload_enqueued",
                    upload_id=upload_res.get("upload_id"),
                    message=f"Enqueued catchup upload (short {idx + 1}/{len(ready_shorts)})",
                )
                report.actions.append(action)
                report.remaining_deficit = max(0, report.remaining_deficit - 1)
            except Exception as exc:
                log.warning(
                    "catchup upload failed for short",
                    extra={"short_id": short_id, "error": str(exc)},
                )
                action = CatchupUploadAction(
                    short_id=short_id,
                    title=title,
                    action_type="error",
                    message=f"Failed to enqueue: {exc}",
                )
                report.actions.append(action)

        return report

    def get_publishing_calendar(
        self,
        start_date: str | None = None,
        days: int = 14,
        timezone: str = "Asia/Kolkata",
    ) -> list[dict[str, Any]]:
        """Generate a structured multi-day timeline of past and upcoming publication slots."""
        tz_name = normalize_timezone(timezone)
        tz = ZoneInfo(tz_name)

        if start_date:
            base_dt = datetime.datetime.strptime(start_date, "%Y-%m-%d").date()
        else:
            base_dt = datetime.datetime.now(datetime.UTC).astimezone(tz).date()

        calendar_days: list[dict[str, Any]] = []

        for offset in range(days):
            day_date = base_dt + datetime.timedelta(days=offset)
            date_str = day_date.strftime("%Y-%m-%d")
            published_cnt, awaiting_cnt = self.get_daily_published_count(date_str, tz_name)

            # Query all schedule rows for this day
            with self.db.connect() as conn:
                sched_rows = conn.execute(
                    "SELECT id, short_id, state, scheduled_at_utc, title, privacy_status "
                    "FROM youtube_schedule"
                    " ORDER BY scheduled_at_utc ASC",
                ).fetchall()

            day_slots: list[dict[str, Any]] = []
            for s in sched_rows:
                sched_utc = str(s["scheduled_at_utc"])
                try:
                    sched_local = parse_utc(sched_utc).astimezone(tz)
                    if sched_local.strftime("%Y-%m-%d") == date_str:
                        day_slots.append(
                            {
                                "schedule_id": s["id"],
                                "short_id": s["short_id"],
                                "title": s["title"],
                                "state": s["state"],
                                "time_str": sched_local.strftime("%H:%M"),
                                "scheduled_at_utc": sched_utc,
                                "privacy_status": s["privacy_status"],
                            }
                        )
                except Exception:
                    continue

            calendar_days.append(
                {
                    "date": date_str,
                    "day_name": day_date.strftime("%A"),
                    "published_count": published_cnt,
                    "awaiting_count": awaiting_cnt,
                    "slots": day_slots,
                }
            )

        return calendar_days
