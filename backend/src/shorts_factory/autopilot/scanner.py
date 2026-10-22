"""Directory scanner for discovering and probing episode video files."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..logging_setup import get_logger
from ..media.ffmpeg import FFmpegService
from .model import AutopilotConfig, AutopilotScanResponse, EpisodeScanItem, EpisodeStatus

if TYPE_CHECKING:
    from ..db.database import Database

log = get_logger("autopilot.scanner")

SUPPORTED_EXTENSIONS = frozenset(
    {
        ".mp4",
        ".mkv",
        ".mov",
        ".avi",
        ".ts",
        ".webm",
        ".m4v",
        ".flv",
        ".wmv",
    }
)


def _natural_sort_key(s: str) -> list[int | str]:
    """Sort strings with embedded numbers naturally (e.g. 'Ep 2' before 'Ep 10')."""
    return [int(text) if text.isdigit() else text.lower() for text in re.split(r"(\d+)", s)]


def calculate_shorts_per_episode(config: AutopilotConfig) -> int:
    """Calculate how many total Shorts will be generated per episode based on config."""
    types = config.short_types
    count = 0
    if types.enable_hindi_recap:
        count += 1
    if types.enable_english_recap:
        count += 1
    if types.enable_action_clips:
        count += types.action_clips_count
    if types.enable_comedy_clips:
        count += types.comedy_clips_count
    if types.enable_dialogue_punchlines:
        count += types.dialogue_punchlines_count
    return max(1, count)


def scan_episodes_directory(
    directory_path: str | Path | None = None,
    config: AutopilotConfig | None = None,
    ffmpeg: FFmpegService | None = None,
    *,
    folder_path: str | Path | None = None,
    min_size_bytes: int = 1024,
    db: Database | None = None,
) -> AutopilotScanResponse:
    """Probe episode files, cross-reference history, and estimate Shorts output."""
    raw_path = folder_path if folder_path is not None else directory_path
    if raw_path is None:
        raw_path = config.folder_path if config else ""

    dir_path = Path(raw_path).expanduser().resolve()
    if not dir_path.exists() or not dir_path.is_dir():
        log.warning("invalid directory path for autopilot scan", extra={"path": str(dir_path)})
        return AutopilotScanResponse(
            folder_path=str(dir_path),
            is_valid_dir=False,
            total_episodes_found=0,
            episodes=[],
            estimated_shorts_total=0,
            estimated_publishing_days=0.0,
        )

    ffmpeg_svc = ffmpeg or FFmpegService()
    discovered_files: list[Path] = []

    for item in dir_path.iterdir():
        if item.is_file() and item.suffix.lower() in SUPPORTED_EXTENSIONS:
            try:
                if item.stat().st_size >= min_size_bytes:
                    discovered_files.append(item)
            except OSError:
                continue

    # Sort files naturally so episodes are processed in chronological order
    discovered_files.sort(key=lambda p: _natural_sort_key(p.name))

    cfg = config or AutopilotConfig(folder_path=str(dir_path))
    shorts_per_ep = calculate_shorts_per_episode(cfg)
    pref = cfg.subtitle_preference

    from ..subtitles.detect import detect_subtitles_for_file, match_subtitle_track

    episodes: list[EpisodeScanItem] = []
    for p in discovered_files:
        size = p.stat().st_size
        duration_s = None
        detected_subs: list[dict[str, Any]] = []
        selected_sub_label: str | None = None
        has_subs = False
        probe_dict: dict[str, Any] = {}
        try:
            probe_result = ffmpeg_svc.probe(p)
            duration_s = (
                round(probe_result.duration_s, 2) if probe_result.duration_s is not None else None
            )
            probe_dict = probe_result.to_dict()
        except Exception as exc:
            log.warning(
                "could not probe episode duration", extra={"file": p.name, "error": str(exc)}
            )

        try:
            tracks = detect_subtitles_for_file(p, probe_dict)
            detected_subs = [t.model_dump() for t in tracks]
            has_subs = len(tracks) > 0
            matched = match_subtitle_track(tracks, pref)
            if matched:
                selected_sub_label = (
                    f"{matched.language_label or matched.language or 'Subtitle'} ({matched.codec})"
                )
            else:
                selected_sub_label = (
                    "Whisper ASR" if pref == "whisper_asr" else "No Subtitle (Whisper ASR)"
                )
        except Exception as exc:
            log.warning(
                "could not detect subtitles for episode", extra={"file": p.name, "error": str(exc)}
            )

        already_proc = False
        existing_types: list[str] = []
        existing_count = 0
        ep_status: EpisodeStatus = "discovered"

        if db is not None:
            try:
                with db.connect() as conn:
                    rows = conn.execute(
                        "SELECT s.requirements_json, s.status FROM shorts s"
                        " JOIN source_videos sv ON sv.id = s.source_id"
                        " WHERE (sv.filename = ? OR sv.storage_path = ?"
                        "        OR (sv.sha256 != '' AND sv.sha256 IN "
                        "(SELECT sha256 FROM source_videos "
                        "WHERE filename = ? OR storage_path = ?)))"
                        " AND s.status != 'failed'",
                        (p.name, str(p), p.name, str(p)),
                    ).fetchall()
                    if rows:
                        existing_count = len(rows)
                        for r in rows:
                            req = json.loads(r["requirements_json"] or "{}")
                            st = req.get("short_type")
                            if st and st not in existing_types:
                                existing_types.append(st)

                        configured_types: set[str] = set()
                        if cfg.short_types.enable_hindi_recap:
                            configured_types.add("hindi_recap")
                        if cfg.short_types.enable_english_recap:
                            configured_types.add("english_recap")
                        if cfg.short_types.enable_action_clips:
                            configured_types.add("action_clip")
                        if cfg.short_types.enable_comedy_clips:
                            configured_types.add("comedy_clip")
                        if cfg.short_types.enable_dialogue_punchlines:
                            configured_types.add("dialogue_punchline")

                        all_configured_done = bool(
                            configured_types and configured_types.issubset(set(existing_types))
                        )
                        has_completed = any(r["status"] == "completed" for r in rows)
                        already_proc = all_configured_done or (
                            has_completed and existing_count >= shorts_per_ep
                        )
                        ep_status = (
                            "completed"
                            if (
                                all_configured_done
                                or (has_completed and existing_count >= shorts_per_ep)
                            )
                            else "processing"
                        )
                    else:
                        src_row = conn.execute(
                            "SELECT status FROM source_videos "
                            "WHERE filename = ? OR storage_path = ?",
                            (p.name, str(p)),
                        ).fetchone()
                        if src_row:
                            ep_status = src_row[
                                "status"
                            ]  # Pydantic validates persisted state below.
            except Exception as exc:
                log.warning(
                    "could not cross-reference DB history during scan",
                    extra={"file": p.name, "error": str(exc)},
                )

        episodes.append(
            EpisodeScanItem(
                filename=p.name,
                filepath=str(p),
                file_size_bytes=size,
                duration_s=duration_s,
                status=ep_status,
                shorts_count=existing_count,
                already_processed=already_proc,
                existing_shorts_types=existing_types,
                existing_shorts_count=existing_count,
                detected_subtitles=detected_subs,
                selected_subtitle=selected_sub_label,
                has_subtitles=has_subs,
            )
        )

    # Total shorts estimate accounts for episodes that haven't been completed yet
    total_new_shorts = 0
    for ep in episodes:
        if ep.already_processed and ep.existing_shorts_count >= shorts_per_ep:
            continue
        remaining = max(0, shorts_per_ep - ep.existing_shorts_count)
        total_new_shorts += remaining if remaining > 0 else shorts_per_ep

    total_shorts = total_new_shorts if total_new_shorts > 0 else (len(episodes) * shorts_per_ep)
    daily_target = max(1, cfg.daily_target)
    est_days = round(total_shorts / daily_target, 1)

    log.info(
        "autopilot scan completed",
        extra={
            "folder": str(dir_path),
            "episodes_found": len(episodes),
            "total_estimated_shorts": total_shorts,
            "estimated_publishing_days": est_days,
        },
    )

    return AutopilotScanResponse(
        folder_path=str(dir_path),
        is_valid_dir=True,
        total_episodes_found=len(episodes),
        episodes=episodes,
        estimated_shorts_total=total_shorts,
        estimated_publishing_days=est_days,
    )
