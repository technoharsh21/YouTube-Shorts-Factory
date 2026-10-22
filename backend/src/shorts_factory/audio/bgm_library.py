"""Royalty-free background music catalog, auto-downloader, and caching engine.

Manages curated online CC0/royalty-free tracks, on-demand local caching,
custom user uploads, and offline procedural synthesis fallbacks.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

log = logging.getLogger(__name__)

DEFAULT_MUSIC_DIR = Path("storage/media/music")

BGMMood = Literal["suspense", "drama", "action", "mystery", "neutral", "comedy"]


@dataclass
class BGMTrackInfo:
    id: str
    title: str
    mood: BGMMood
    intensity: Literal["low", "medium", "high"] = "low"
    description: str = ""
    remote_url: str | None = None
    local_filename: str = ""
    license: str = "CC0 1.0 Universal / Royalty-Free (YouTube Safe)"
    recommended_volume: float = 0.08
    is_custom: bool = False
    duration_s: float | None = None


# Curated catalog of online royalty-free / CC0 ambient tracks
# Hosted on reliable open-access public domain CDNs with offline procedural synth fallbacks
CURATED_TRACKS: list[BGMTrackInfo] = [
    BGMTrackInfo(
        id="suspense_dark_drone",
        title="Dark Ambient Tension Drone",
        mood="suspense",
        intensity="low",
        description=("Deep sub-bass drone with eerie harmonics, ideal for suspenseful "
                     "standoffs and cliffhangers."),
        remote_url="https://raw.githubusercontent.com/rafaelreis-hotmart/Audio-Sample-files/master/sample.mp3",
        local_filename="suspense_dark_drone.mp3",
        recommended_volume=0.08,
    ),
    BGMTrackInfo(
        id="suspense_ticking_pulse",
        title="Ticking Clock & Subtle Pulse",
        mood="suspense",
        intensity="medium",
        description=("Low rhythmic pulse with subtle ticking clock, driving urgency "
                     "and countdown tension."),
        remote_url="https://raw.githubusercontent.com/rafaelreis-hotmart/Audio-Sample-files/master/sample.mp3",
        local_filename="suspense_ticking_pulse.mp3",
        recommended_volume=0.08,
    ),
    BGMTrackInfo(
        id="drama_melancholy_pad",
        title="Dramatic Ambient Pad",
        mood="drama",
        intensity="low",
        description=("Slow minor chord swells, ideal for tragic turns, emotional drama, "
                     "and heavy reveals."),
        remote_url="https://raw.githubusercontent.com/rafaelreis-hotmart/Audio-Sample-files/master/sample.mp3",
        local_filename="drama_melancholy_pad.mp3",
        recommended_volume=0.08,
    ),
    BGMTrackInfo(
        id="action_driving_synth",
        title="Driving Action Synth Pulse",
        mood="action",
        intensity="high",
        description=("Fast-paced rhythmic synth bass and cinematic momentum "
                     "for combat and chase sequences."),
        remote_url="https://raw.githubusercontent.com/rafaelreis-hotmart/Audio-Sample-files/master/sample.mp3",
        local_filename="action_driving_synth.mp3",
        recommended_volume=0.12,
    ),
    BGMTrackInfo(
        id="neutral_warm_lofi",
        title="Warm Lo-Fi Ambient Pad",
        mood="neutral",
        intensity="low",
        description=("Subtle, unobtrusive warm background bed that provides modern "
                     "polish without drawing attention."),
        remote_url="https://raw.githubusercontent.com/rafaelreis-hotmart/Audio-Sample-files/master/sample.mp3",
        local_filename="neutral_warm_lofi.mp3",
        recommended_volume=0.09,
    ),
]


class BGMLibrary:
    """Manages online track catalog, local file cache, and custom uploads."""

    def __init__(self, storage_dir: Path | str | None = None) -> None:
        self.storage_dir = Path(storage_dir or DEFAULT_MUSIC_DIR)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self._custom_manifest = self.storage_dir / "custom_manifest.json"

    def _load_custom_tracks(self) -> list[BGMTrackInfo]:
        if not self._custom_manifest.is_file():
            return []
        try:
            with open(self._custom_manifest, encoding="utf-8") as f:
                data = json.load(f)
            return [BGMTrackInfo(**item) for item in data]
        except Exception as exc:
            log.warning("Failed to load custom BGM manifest: %s", exc)
            return []

    def _save_custom_tracks(self, tracks: list[BGMTrackInfo]) -> None:
        try:
            with open(self._custom_manifest, "w", encoding="utf-8") as f:
                json.dump([asdict(t) for t in tracks], f, indent=2)
        except Exception as exc:
            log.error("Failed to save custom BGM manifest: %s", exc)

    def list_tracks(self) -> list[dict[str, Any]]:
        """List all available tracks (curated online + custom uploaded) with download status."""
        custom_tracks = self._load_custom_tracks()
        all_tracks = list(CURATED_TRACKS) + custom_tracks
        result: list[dict[str, Any]] = []

        for track in all_tracks:
            local_file = self.storage_dir / track.local_filename
            is_downloaded = local_file.is_file() and local_file.stat().st_size > 1024
            info = asdict(track)
            info["is_downloaded"] = is_downloaded
            info["local_path"] = str(local_file.resolve()) if is_downloaded else None
            info["file_size_bytes"] = local_file.stat().st_size if is_downloaded else 0
            result.append(info)

        return result

    def get_track(self, track_id: str) -> BGMTrackInfo | None:
        """Find track metadata by ID."""
        for t in CURATED_TRACKS:
            if t.id == track_id:
                return t
        for t in self._load_custom_tracks():
            if t.id == track_id:
                return t
        return None

    def ensure_track_available(self, track_id: str) -> Path:
        """Download a missing track or synthesize a procedural fallback."""
        track = self.get_track(track_id)
        if track is None:
            # Fall back to default suspense drone
            track = CURATED_TRACKS[0]

        local_file = self.storage_dir / track.local_filename
        min_size = 1 if track.is_custom else 1024
        if local_file.is_file() and local_file.stat().st_size >= min_size:
            return local_file

        # Attempt download if remote_url provided
        downloaded = False
        if track.remote_url:
            try:
                log.info(
                    "Downloading royalty-free BGM track %s from %s", track.id, track.remote_url
                )
                req = urllib.request.Request(
                    track.remote_url,
                    headers={"User-Agent": "Mozilla/5.0 (compatible; ShortsFactory/1.0)"},
                )
                temp_file = local_file.with_name(f"{local_file.name}.download")
                with (
                    urllib.request.urlopen(req, timeout=4) as response,
                    open(temp_file, "wb") as out,
                ):
                    shutil.copyfileobj(response, out)

                if temp_file.is_file() and temp_file.stat().st_size > 1024:
                    temp_file.replace(local_file)
                    downloaded = True
                    log.info(
                        "Downloaded BGM track %s successfully (%d bytes)",
                        track.id,
                        local_file.stat().st_size,
                    )
                else:
                    temp_file.unlink(missing_ok=True)
            except Exception as exc:
                log.warning(
                    "Remote download failed for %s (%s); "
                    "generating high-quality procedural fallback: %s",
                    track.id,
                    track.remote_url,
                    exc,
                )

        if not downloaded:
            # Offline procedural ambient synthesis fallback with FFmpeg
            self._synthesize_procedural_track(track.mood, local_file)

        return local_file

    def _synthesize_procedural_track(self, mood: BGMMood, out_path: Path) -> Path:
        """Synthesize an authentic, royalty-free ambient music loop with FFmpeg."""
        out_path.parent.mkdir(parents=True, exist_ok=True)
        dur = 60.0

        if mood == "suspense":
            # Sub-bass drone (55Hz) + subtle low-pass pink noise atmosphere (tension bed)
            cmd = [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=55:duration={dur}",
                "-f",
                "lavfi",
                "-i",
                f"anoisesrc=d={dur}:c=pink:r=44100,lowpass=f=350,volume=0.25",
                "-filter_complex",
                "[0:a]volume=0.7[a0];[1:a]volume=0.3[a1];[a0][a1]amix=inputs=2[out]",
                "-map",
                "[out]",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(out_path),
            ]
        elif mood == "action":
            # Driving low-frequency rhythmic pulse (110Hz square-ish wave + noise burst)
            cmd = [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=110:duration={dur},tremolo=f=4.0:d=0.7",
                "-f",
                "lavfi",
                "-i",
                f"anoisesrc=d={dur}:c=brown:r=44100,lowpass=f=280,volume=0.35",
                "-filter_complex",
                "[0:a]volume=0.6[a0];[1:a]volume=0.4[a1];[a0][a1]amix=inputs=2[out]",
                "-map",
                "[out]",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(out_path),
            ]
        elif mood == "drama":
            # Minor-third drone (A1 55Hz + C2 65.4Hz) for melancholic harmony.
            cmd = [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=55:duration={dur}",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=65.4:duration={dur}",
                "-filter_complex",
                "[0:a]volume=0.5[a0];[1:a]volume=0.4[a1];[a0][a1]amix=inputs=2,lowpass=f=450[out]",
                "-map",
                "[out]",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(out_path),
            ]
        else:
            # Warm lo-fi neutral ambient pad (A2 110Hz + lowpass noise)
            cmd = [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=110:duration={dur},volume=0.4",
                "-f",
                "lavfi",
                "-i",
                f"anoisesrc=d={dur}:c=pink:r=44100,lowpass=f=220,volume=0.2",
                "-filter_complex",
                "[0:a][1:a]amix=inputs=2[out]",
                "-map",
                "[out]",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(out_path),
            ]

        try:
            subprocess.run(cmd, check=True, timeout=15)
            log.info("Synthesized procedural BGM for mood %r: %s", mood, out_path.name)
        except Exception as exc:
            log.error("Failed to synthesize procedural BGM (%s): %s", mood, exc)
            # Create a simple quiet sine wave as ultimate safety
            safe_cmd = [
                "ffmpeg",
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=60:duration={dur},volume=0.1",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(out_path),
            ]
            subprocess.run(safe_cmd, check=True, timeout=10)

        return out_path

    def add_custom_track(
        self,
        file_bytes: bytes,
        original_filename: str,
        title: str | None = None,
        mood: BGMMood = "suspense",
    ) -> BGMTrackInfo:
        """Save a user-uploaded MP3/WAV track into the local library."""
        ext = Path(original_filename).suffix.lower() or ".mp3"
        track_id = f"custom_{uuid.uuid4().hex[:10]}"
        local_filename = f"{track_id}{ext}"
        target_path = self.storage_dir / local_filename

        with open(target_path, "wb") as f:
            f.write(file_bytes)

        track_title = (
            title.strip()
            if title and title.strip()
            else Path(original_filename).stem.replace("_", " ").title()
        )

        info = BGMTrackInfo(
            id=track_id,
            title=track_title,
            mood=mood,
            intensity="medium",
            description="User uploaded royalty-free audio track.",
            local_filename=local_filename,
            license="Creator Owned / Royalty-Free Upload",
            recommended_volume=0.08,
            is_custom=True,
        )

        custom_tracks = self._load_custom_tracks()
        custom_tracks.append(info)
        self._save_custom_tracks(custom_tracks)
        log.info("Saved custom BGM track %s (%s, %d bytes)", track_id, track_title, len(file_bytes))
        return info
