"""Unit tests for Multi-Timeline Sectioning & Crop Cuts."""

import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from shorts_factory.candidates.recap import generate_episode_recap_candidate
from shorts_factory.candidates.requirements import (
    ShortRequirements,
    TimelineCut,
    normalize_timeline_cuts,
)
from shorts_factory.candidates.windows import WindowConfig, generate_windows
from shorts_factory.generation import GenerationConfig
from shorts_factory.media.scenes import SceneItem, ScenesDocument
from shorts_factory.media.transcript import TranscriptDocument, TranscriptSegment


def test_timeline_cut_validation() -> None:
    """TimelineCut requires end_s > start_s and non-negative timestamps."""
    cut = TimelineCut(start_s=90.0, end_s=180.0, label="anime_op")
    assert cut.start_s == 90.0
    assert cut.end_s == 180.0
    assert cut.label == "anime_op"

    with pytest.raises(ValueError, match="must be greater than"):
        TimelineCut(start_s=180.0, end_s=90.0)

    with pytest.raises(ValueError, match="must be greater than"):
        TimelineCut(start_s=100.0, end_s=100.0)


def test_normalize_timeline_cuts_merges_legacy_and_explicit() -> None:
    """normalize_timeline_cuts converts intro_skip_s & outro_skip_s and collapses overlaps."""
    cuts = [
        TimelineCut(start_s=100.0, end_s=180.0, label="mid_intro"),
        TimelineCut(start_s=150.0, end_s=210.0, label="sponsor"),
    ]
    # intro_skip_s=30 adds [0, 30]
    # outro_skip_s=60 on 1000s duration adds [940, 1000]
    norm = normalize_timeline_cuts(
        cuts,
        intro_skip_s=30.0,
        outro_skip_s=60.0,
        source_duration_s=1000.0,
    )

    assert len(norm) == 3
    # First: [0.0, 30.0]
    assert norm[0].start_s == 0.0
    assert norm[0].end_s == 30.0
    assert norm[0].label == "intro"

    # Second: collapsed [100.0, 210.0]
    assert norm[1].start_s == 100.0
    assert norm[1].end_s == 210.0
    assert "mid_intro" in norm[1].label

    # Third: [940.0, 1000.0]
    assert norm[2].start_s == 940.0
    assert norm[2].end_s == 1000.0
    assert norm[2].label == "outro"


def test_windows_omit_mid_episode_intro() -> None:
    """Candidate window generation excludes mid-episode intro cuts."""
    # Transcript with:
    # 0..60s: Cold open prologue
    # 60..150s: Opening theme song (OP) in between
    # 150..300s: Main episode dialogue
    tx = TranscriptDocument(
        source_sha256="c" * 64,
        source_duration_s=300.0,
        language="en",
        language_probability=0.99,
        created_at=datetime.now(UTC),
        segments=[
            TranscriptSegment(id="s1", start=5.0, end=25.0, text="Cold open hook happens here."),
            TranscriptSegment(
                id="s2", start=30.0, end=55.0, text="More prologue before opening song."
            ),
            TranscriptSegment(
                id="s3_op", start=70.0, end=140.0, text="Catchy anime opening lyrics singing."
            ),
            TranscriptSegment(
                id="s4", start=160.0, end=190.0, text="Main plot begins after the opening."
            ),
            TranscriptSegment(
                id="s5", start=200.0, end=240.0, text="Hero fights villain in intense climax."
            ),
            TranscriptSegment(id="s6", start=250.0, end=290.0, text="Resolution of the battle."),
        ],
    )

    cfg = WindowConfig(
        target_duration_s=30.0,
        min_duration_s=15.0,
        max_duration_s=50.0,
        overlap_s=5.0,
        timeline_cuts=[
            TimelineCut(start_s=60.0, end_s=150.0, label="mid_intro"),
        ],
    )

    windows = generate_windows(tx, None, cfg)
    assert len(windows) > 0

    # Ensure NO candidate window overlaps with the mid-intro [60, 150]
    for w in windows:
        # Check window edges
        assert not (60.0 <= w.start_s < 150.0), f"Window started inside cut: {w.start_s}"
        assert not (60.0 < w.end_s <= 150.0), f"Window ended inside cut: {w.end_s}"
        assert not (w.start_s < 60.0 and w.end_s > 150.0), "Window bridged across cut"

        # Check segments
        seg_ids = [s.id for s in w.segments]
        assert "s3_op" not in seg_ids, "Cut opening lyrics included in candidate segments"


def test_recap_candidate_skips_mid_episode_cuts() -> None:
    """Episode recap candidate samples scenes omitting mid-episode cuts."""
    tx = TranscriptDocument(
        source_sha256="d" * 64,
        source_duration_s=1200.0,
        language="en",
        language_probability=0.98,
        created_at=datetime.now(UTC),
        segments=[
            TranscriptSegment(id="s1", start=10.0, end=30.0, text="Prologue story begins."),
            TranscriptSegment(id="s2_theme", start=90.0, end=180.0, text="Theme song plays here."),
            TranscriptSegment(id="s3", start=300.0, end=350.0, text="Main conflict develops."),
            TranscriptSegment(
                id="s4_ad", start=600.0, end=630.0, text="Mid-episode commercial bumper."
            ),
            TranscriptSegment(id="s5", start=800.0, end=850.0, text="Climactic battle unfolds."),
            TranscriptSegment(
                id="s6_outro", start=1100.0, end=1180.0, text="Ending credits theme."
            ),
        ],
    )
    sc = ScenesDocument(
        source_sha256="d" * 64,
        threshold=27.0,
        min_scene_len=15,
        source_duration_s=1200.0,
        created_at=datetime.now(UTC),
        scenes=[
            SceneItem(id="sc_prologue", start=0.0, end=80.0, duration=80.0),
            SceneItem(id="sc_theme", start=85.0, end=185.0, duration=100.0),
            SceneItem(id="sc_act1", start=190.0, end=590.0, duration=400.0),
            SceneItem(id="sc_ad", start=595.0, end=635.0, duration=40.0),
            SceneItem(id="sc_act2", start=640.0, end=1090.0, duration=450.0),
            SceneItem(id="sc_credits", start=1095.0, end=1200.0, duration=105.0),
        ],
    )

    cand = generate_episode_recap_candidate(
        transcript=tx,
        scenes=sc,
        source_id="src_recap",
        project_id="proj_recap",
        source_sha256="d" * 64,
        target_duration_s=60.0,
        timeline_cuts=[
            TimelineCut(start_s=85.0, end_s=185.0, label="opening_theme"),
            TimelineCut(start_s=595.0, end_s=635.0, label="commercial"),
            TimelineCut(start_s=1095.0, end_s=1200.0, label="credits"),
        ],
    )

    assert "s2_theme" not in cand.transcript_segment_ids
    assert "s4_ad" not in cand.transcript_segment_ids
    assert "s6_outro" not in cand.transcript_segment_ids
    assert "s1" in cand.transcript_segment_ids
    assert "s3" in cand.transcript_segment_ids
    assert "s5" in cand.transcript_segment_ids

    assert "sc_theme" not in cand.scene_ids
    assert "sc_ad" not in cand.scene_ids
    assert "sc_credits" not in cand.scene_ids
    assert "sc_prologue" in cand.scene_ids
    assert "sc_act1" in cand.scene_ids
    assert "sc_act2" in cand.scene_ids


def test_generation_config_roundtrips_timeline_cuts() -> None:
    """GenerationConfig serializes and deserializes timeline_cuts."""
    cfg = GenerationConfig(
        timeline_cuts=[
            TimelineCut(start_s=90.0, end_s=180.0, label="opening"),
            TimelineCut(start_s=600.0, end_s=630.0, label="ad"),
        ]
    )
    dumped = cfg.model_dump(mode="json", exclude_none=True)
    assert "timeline_cuts" in dumped
    assert len(dumped["timeline_cuts"]) == 2

    reqs = ShortRequirements.model_validate(
        {
            "timeline_cuts": dumped["timeline_cuts"],
        }
    )
    assert len(reqs.timeline_cuts) == 2
    assert reqs.timeline_cuts[0].start_s == 90.0
    assert reqs.timeline_cuts[0].label == "opening"


def test_source_media_video_endpoint(tmp_path: Path) -> None:
    """GET /sources/{source_id}/media/video returns video file for live preview."""
    from fastapi.testclient import TestClient

    from shorts_factory.api.main import create_app
    from shorts_factory.config import Settings

    db_path = tmp_path / "db" / "test.db"
    media_root = tmp_path / "media"
    media_root.mkdir(parents=True)
    settings = Settings(
        _env_file=None,
        db_path=db_path,
        media_root=media_root,
        temp_dir=tmp_path / "tmp",
    )
    app = create_app(settings)

    with TestClient(app) as client:
        # Create dummy video file
        dummy_video = media_root / "sample.mp4"
        dummy_video.write_bytes(b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom")

        # Create project via API
        proj_resp = client.post("/projects/", json={"name": "Test Proj"})
        assert proj_resp.status_code == 201
        proj_id = proj_resp.json()["id"]

        # Import source via API
        src_resp = client.post(
            "/sources/import",
            json={
                "project_id": proj_id,
                "source_path": str(dummy_video),
            },
        )
        assert src_resp.status_code == 201
        src_id = src_resp.json()["id"]

        # 1. Successful stream
        resp = client.get(f"/sources/{src_id}/media/video")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("video/mp4")
        assert resp.content == dummy_video.read_bytes()

        # 2. Non-existent source 404
        resp_404 = client.get("/sources/unknown_id/media/video")
        assert resp_404.status_code == 404


def test_mkv_source_serves_cached_playable_mp4_preview(tmp_path: Path) -> None:
    """A non-browser source must yield a complete seekable H.264 preview."""
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg tools unavailable")

    from fastapi.testclient import TestClient

    from shorts_factory.api.main import create_app
    from shorts_factory.config import Settings
    from shorts_factory.db.database import Database
    from shorts_factory.db.repos import ProjectRepository, SourceVideoRepository

    original = tmp_path / "source.mkv"
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
         "-i", "testsrc2=size=160x90:rate=12", "-t", "1", "-c:v", "mpeg4",
         "-y", str(original)],
        check=True, timeout=30, capture_output=True,
    )
    settings = Settings(_env_file=None, db_path=tmp_path / "preview.db",
                        media_root=tmp_path / "media", temp_dir=tmp_path / "tmp")
    db = Database(settings.db_path)
    db.migrate()
    project = ProjectRepository(db).create("Preview test", str(tmp_path))
    source = SourceVideoRepository(db).register(
        project.id, original.name, str(original), media_info={"video": {"codec": "mpeg4"}}
    )
    with TestClient(create_app(settings)) as client:
        url = f"/sources/{source.id}/media/video"
        first = client.get(url)
        assert first.status_code == 200
        assert first.headers["content-type"].startswith("video/mp4")
        preview = tmp_path / f"{source.id}_preview.mp4"
        assert first.content == preview.read_bytes()
        assert client.get(url).content == first.content
        assert not (tmp_path / f"{source.id}_preview.partial.mp4").exists()

    codec = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=codec_name", "-of", "default=noprint_wrappers=1:nokey=1", str(preview)],
        check=True, timeout=10, capture_output=True, text=True,
    )
    assert codec.stdout.strip() == "h264"
