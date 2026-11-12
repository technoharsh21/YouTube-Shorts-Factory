"""Tests for subtitle-track detection + transcript-source selection.

Three layers:

1. Unit — ``subtitles/detect.py``: embedded + sidecar discovery, language
   parsing, bitmap exclusion, choice status, auto-selection, JSON parsing.
2. API — the analyze gate (409 ``subtitle_choice_required`` for multiple
   tracks; automatic persisted choice for single / none), the
   subtitle-tracks / subtitle-selection endpoints (validation +
   persistence), and the stamping of the choice into Short/batch
   requirements (incl. preservation across regenerate).
3. Pipeline — ``handle_transcribe`` honors the selection end-to-end on
   media with REAL subtitle streams (ffmpeg-muxed MKV): chosen embedded
   track, external sidecar, whisper fallback when the choice was automatic,
   loud failure when an explicit choice breaks, hard stop when multiple
   tracks are unchosen.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.models import SourceVideo
from shorts_factory.subtitles.detect import (
    SubtitleSelection,
    SubtitleTrack,
    auto_selection,
    choice_status,
    detect_subtitle_tracks,
    find_track,
    selection_from_json,
)

# ── 1. Unit: detection ───────────────────────────────────────────────────────

_NOW = datetime.now(UTC)


def _src(tmp_path: Path, *, subs: list[dict], filename: str = "movie.mp4",
         selection: dict | None = None) -> SourceVideo:
    storage = tmp_path / filename
    storage.write_bytes(b"not-really-media-but-detection-probes-DB")
    return SourceVideo(
        id="src-1", project_id="p1", filename=filename,
        storage_path=str(storage),
        media_info={"subtitles": subs},
        subtitle_selection=selection or {},
        created_at=_NOW, updated_at=_NOW,
    )


def test_detect_embedded_and_sidecar_tracks(tmp_path: Path) -> None:
    src = _src(tmp_path, subs=[
        {"stream_index": 0, "codec": "subrip", "language": "eng",
         "title": "Comments", "is_default": True},
        {"stream_index": 1, "codec": "hdmv_pgs_subtitle", "language": "spa"},
    ])
    (tmp_path / "movie.fre.srt").write_text("1\nx\n")
    (tmp_path / "otherlang.vtt").write_text("WEBVTT\n")  # not this source

    tracks = detect_subtitle_tracks(src)
    ids = {t.id for t in tracks}
    assert ids == {"emb:0", "emb:1", "ext:movie.fre.srt"}
    emb = find_track(tracks, "emb:0")
    assert emb is not None and emb.extractable and emb.is_default
    assert emb.language_label == "English"
    pgs = find_track(tracks, "emb:1")
    assert pgs is not None and not pgs.extractable  # bitmap
    side = find_track(tracks, "ext:movie.fre.srt")
    assert side is not None and side.language == "fre" and side.extractable
    assert "otherlang.vtt" not in {t.filename for t in tracks}


def test_sidecar_without_language_and_choice_status(tmp_path: Path) -> None:
    src = _src(tmp_path, subs=[])
    (tmp_path / "movie.srt").write_text("1\nx\n")
    tracks = detect_subtitle_tracks(src)
    assert len(tracks) == 1 and tracks[0].language is None
    assert choice_status(tracks) == "single"
    assert choice_status([]) == "no_subtitles"
    src2 = _src(tmp_path, subs=[
        {"stream_index": 0, "codec": "ass", "language": "eng"},
        {"stream_index": 1, "codec": "mov_text", "language": "hin"},
    ], filename="movie2.mp4")
    assert choice_status(detect_subtitle_tracks(src2)) == "multiple"


def test_selection_json_roundtrip_and_corruption() -> None:
    assert selection_from_json(None) is None
    assert selection_from_json({}) is None
    assert selection_from_json({"garbage": 1}) is None
    sel = SubtitleSelection(
        method="subtitle_track",
        track=SubtitleTrack(id="emb:0", origin="embedded", stream_index=0,
                            codec="subrip", language="eng"))
    back = selection_from_json(sel.model_dump(mode="json"))
    assert back is not None and back.track is not None
    assert back.track.id == "emb:0"


def test_auto_selection_rules(tmp_path: Path) -> None:
    assert auto_selection([]) is None
    two = _src(tmp_path, subs=[
        {"stream_index": 0, "codec": "subrip", "language": "eng"},
        {"stream_index": 1, "codec": "ass", "language": "spa"},
    ])
    assert auto_selection(detect_subtitle_tracks(two)) is None
    one = _src(tmp_path, subs=[
        {"stream_index": 0, "codec": "subrip", "language": "eng"}],
        filename="one.mp4")
    sel = auto_selection(detect_subtitle_tracks(one))
    assert sel is not None and sel.auto and sel.method == "subtitle_track"


# ── 2. API ───────────────────────────────────────────────────────────────────


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "subs_test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )
    with TestClient(create_app(settings)) as c:
        yield c


def _mk_source(client: TestClient, *, subs: list[dict]) -> str:
    """Registered+hashed source with given embedded subtitle streams."""
    from shorts_factory.api.routes import _db
    from shorts_factory.db.repos import ProjectRepository, SourceVideoRepository

    assert _db is not None
    project = ProjectRepository(_db).create("subs api", storage_path="")
    src = SourceVideoRepository(_db).register(
        project_id=project.id, filename="v.mp4",
        storage_path="/nonexistent/v.mp4", media_info={"subtitles": subs})
    with _db.connect() as conn:
        conn.execute("UPDATE source_videos SET sha256 = ? WHERE id = ?",
                     ("b" * 64, src.id))
    return src.id


def _get_selection(client: TestClient, source_id: str) -> dict:
    return client.get(f"/sources/{source_id}").json()["subtitle_selection"]


def test_subtitle_tracks_endpoint(client: TestClient) -> None:
    sid = _mk_source(client, subs=[
        {"stream_index": 0, "codec": "subrip", "language": "eng"},
        {"stream_index": 1, "codec": "ass", "language": "hin"},
        {"stream_index": 2, "codec": "hdmv_pgs_subtitle", "language": "deu"},
    ])
    body = client.get(f"/sources/{sid}/subtitle-tracks").json()
    assert body["status"] == "multiple"
    assert body["selection"] is None
    assert body["audio_transcription_available"] is True
    assert {t["id"] for t in body["tracks"]} == {"emb:0", "emb:1", "emb:2"}
    assert client.get("/sources/nope/subtitle-tracks").status_code == 404


def test_analyze_gated_until_choice(client: TestClient) -> None:
    sid = _mk_source(client, subs=[
        {"stream_index": 0, "codec": "subrip", "language": "eng"},
        {"stream_index": 1, "codec": "ass", "language": "hin"},
    ])
    r = client.post(f"/sources/{sid}/analyze")
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["reason"] == "subtitle_choice_required"
    assert {t["id"] for t in detail["tracks"]} == {"emb:0", "emb:1"}

    # Bad picks are rejected…
    assert client.post(f"/sources/{sid}/subtitle-selection",
                       json={"method": "subtitle_track",
                             "track_id": "emb:9"}).status_code == 422
    assert client.post(f"/sources/{sid}/subtitle-selection",
                       json={"method": "subtitle_track"}).status_code == 422
    # …and unknown sidecar ids…
    assert client.post(f"/sources/{sid}/subtitle-selection",
                       json={"method": "subtitle_track",
                             "track_id": "ext:nope.srt"}).status_code == 422

    # …but a real pick goes through and unlocks analysis.
    r2 = client.post(f"/sources/{sid}/subtitle-selection",
                     json={"method": "subtitle_track", "track_id": "emb:1"})
    assert r2.status_code == 200
    sel = r2.json()["subtitle_selection"]
    assert sel["method"] == "subtitle_track"
    assert sel["track"]["id"] == "emb:1"
    assert sel["auto"] is False and sel["selected_at"]
    r3 = client.post(f"/sources/{sid}/analyze")
    assert r3.status_code == 202


def test_selection_survives_reruns_and_can_switch_to_audio(
        client: TestClient) -> None:
    sid = _mk_source(client, subs=[
        {"stream_index": 0, "codec": "subrip", "language": "eng"},
        {"stream_index": 1, "codec": "ass", "language": "hin"},
    ])
    client.post(f"/sources/{sid}/subtitle-selection",
                json={"method": "subtitle_track", "track_id": "emb:0"})
    assert _get_selection(client, sid)["track"]["id"] == "emb:0"
    # A re-analyze never re-decides: still 202 without touching selection.
    assert client.post(f"/sources/{sid}/analyze").status_code == 202
    assert _get_selection(client, sid)["track"]["id"] == "emb:0"
    # Explicit switch to audio transcription is allowed and persisted.
    client.post(f"/sources/{sid}/subtitle-selection",
                json={"method": "transcription"})
    assert _get_selection(client, sid)["method"] == "transcription"


def test_single_track_auto_choice_persisted(client: TestClient) -> None:
    sid = _mk_source(client, subs=[
        {"stream_index": 0, "codec": "mov_text", "language": "por"},
    ])
    assert client.post(f"/sources/{sid}/analyze").status_code == 202
    sel = _get_selection(client, sid)
    assert sel["auto"] is True
    assert sel["method"] == "subtitle_track"
    assert sel["track"]["id"] == "emb:0"


def test_no_subtitles_auto_transcription(client: TestClient) -> None:
    sid = _mk_source(client, subs=[])
    assert client.post(f"/sources/{sid}/analyze").status_code == 202
    sel = _get_selection(client, sid)
    assert sel == {**sel, "method": "transcription", "auto": True,
                   "track": None}


def test_short_and_batch_requirements_carry_selection(
        client: TestClient) -> None:
    from test_generation_config import _seed

    ids = _seed(client)
    selection = {
        "method": "subtitle_track", "auto": False,
        "track": {"id": "emb:0", "origin": "embedded", "stream_index": 0,
                  "codec": "subrip", "language": "eng",
                  "language_label": "English", "title": None,
                  "is_default": True, "is_forced": False,
                  "extractable": True, "label": "English — SUBRIP track"},
        "selected_at": _NOW.isoformat(),
    }
    from shorts_factory.api.routes import _db

    assert _db is not None
    from shorts_factory.db.repos import SourceVideoRepository

    SourceVideoRepository(_db).set_subtitle_selection(
        ids["source_id"], selection)

    r = client.post("/shorts/", json={"candidate_id": ids["candidate_id"]})
    assert r.status_code == 202, r.text
    req = r.json()["short"]["requirements"]
    assert req["subtitle_selection"]["track"]["id"] == "emb:0"

    rb = client.post("/batches/", json={
        "source_id": ids["source_id"], "run_id": ids["run_id"],
        "count": 2, "requirements": {}})
    assert rb.status_code == 201, rb.text
    assert rb.json()["batch"]["requirements"]["subtitle_selection"][
        "track"]["id"] == "emb:0"


def test_regenerate_preserves_subtitle_selection(
        client: TestClient) -> None:
    from shorts_factory.api.routes import _db
    from shorts_factory.db.repos import SourceVideoRepository
    from test_generation_config import _seed

    ids = _seed(client)
    SourceVideoRepository(_db).set_subtitle_selection(ids["source_id"], {
        "method": "transcription", "auto": False, "track": None,
        "selected_at": _NOW.isoformat()})
    r = client.post("/shorts/", json={"candidate_id": ids["candidate_id"]})
    short_id = r.json()["short"]["id"]
    r2 = client.post(f"/shorts/{short_id}/regenerate",
                     json={"requested_changes": "punchier"})
    assert r2.status_code == 202, r2.text
    sel = r2.json()["short"]["requirements"]["subtitle_selection"]
    assert sel["method"] == "transcription"


# ── 3. Pipeline: handle_transcribe honors the selection ─────────────────────

@pytest.fixture(scope="session")
def subbed_mkv(tmp_path_factory) -> Path:
    """Real 2s video with TWO embedded SRT streams (eng + spa)."""
    root = tmp_path_factory.mktemp("sub_media")
    eng = root / "eng.srt"
    eng.write_text(
        "1\n00:00:00,500 --> 00:00:01,500\nHello from the english track\n")
    spa = root / "spa.srt"
    spa.write_text(
        "1\n00:00:00,500 --> 00:00:01,500\nHola desde la pista espanola\n")
    out = root / "subbed.mkv"
    res = subprocess.run(
        ["ffmpeg", "-y",
         "-f", "lavfi", "-i", "testsrc2=duration=2:size=320x240:rate=15",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
         "-i", str(eng), "-i", str(spa),
         "-map", "0:v", "-map", "1:a", "-map", "2", "-map", "3",
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-c:s", "srt",
         "-metadata:s:s:0", "language=eng",
         "-metadata:s:s:1", "language=spa",
         "-shortest", str(out)],
        capture_output=True, text=True)
    assert res.returncode == 0, res.stderr[-400:]
    return out


@pytest.fixture
def proj(db) -> str:
    from shorts_factory.db.repos import ProjectRepository

    return ProjectRepository(db).create("subs-pipeline", storage_path="").id


@pytest.fixture
def pdeps(db, storage, settings):
    from shorts_factory.db.repos import ArtifactRepository, SourceVideoRepository
    from shorts_factory.media.ffmpeg import FFmpegService
    from shorts_factory.pipeline import StageDeps

    return StageDeps(
        sources=SourceVideoRepository(db),
        artifacts=ArtifactRepository(db),
        storage=storage, settings=settings,
        media=FFmpegService.from_settings(settings))


class _FakeRaw:
    language = "en"
    language_probability = 0.99
    duration_s = 2.0
    segments: list = []


class _FakeTranscriber:
    """Stands in for faster-whisper so fallback paths are testable."""

    called = False

    def config_fingerprint(self) -> str:
        return "fake-whisper-fp"

    def transcribe(self, path: Path):
        type(self).called = True
        return _FakeRaw()

    def provenance(self) -> dict:
        return {"model": "tiny", "device": "cpu", "compute_type": "int8",
                "word_timestamps": False, "configured_language": ""}


def _seed_video(db, pdeps, video: Path, proj: str, *, with_audio: bool = True):
    """Register + hash + probe a real file; fake the audio artifact."""
    from shorts_factory.db.repos import ArtifactRepository, SourceVideoRepository
    from shorts_factory.media.hashing import sha256_file
    from shorts_factory.pipeline.stages import ARTIFACT_KIND

    sv = SourceVideoRepository(db)
    info = pdeps.media.probe(video)
    src = sv.register(proj, video.name, storage_path=str(video),
                      media_info=info.to_dict())
    sv.finalize_import(src.id, sha256=sha256_file(video),
                       size_bytes=video.stat().st_size,
                       storage_path=str(video))
    if with_audio:
        wav = video.parent / f"{video.name}.fake.wav"
        if not wav.is_file():
            wav.write_bytes(b"RIFF" + b"\x00" * 100 + b"WAVE")
        ArtifactRepository(db).record(
            kind=ARTIFACT_KIND["audio.extract"], storage_path=str(wav),
            project_id=proj, source_id=src.id,
            meta={"stage": "audio.extract", "skipped": False})
    return sv.get(src.id)


def _job(source_id: str, proj: str) -> MagicMock:
    j = MagicMock()
    j.id = "job-t"
    j.input = {"source_id": source_id, "project_id": proj}
    return j


def _mock_q() -> MagicMock:
    q = MagicMock()
    q.is_cancelled = MagicMock(return_value=False)
    return q


def test_transcribe_hard_stops_on_unchosen_multiple(
        pdeps, db, proj, subbed_mkv) -> None:
    from shorts_factory.pipeline.stages import handle_transcribe

    src = _seed_video(db, pdeps, subbed_mkv, proj)
    q = _mock_q()
    handle_transcribe(_job(src.id, proj), q, pdeps)
    q.complete.assert_not_called()
    q.fail.assert_called_once()
    assert "subtitle_choice_required" in q.fail.call_args[0][1]


def test_transcribe_uses_explicit_embedded_track(
        pdeps, db, proj, subbed_mkv) -> None:
    from shorts_factory.db.repos import ArtifactRepository, SourceVideoRepository
    from shorts_factory.pipeline.stages import ARTIFACT_KIND, handle_transcribe
    from shorts_factory.subtitles.detect import SubtitleSelection, find_track

    src = _seed_video(db, pdeps, subbed_mkv, proj)
    tracks = detect_subtitle_tracks(src)
    spa = find_track(tracks, "emb:1")
    assert spa is not None
    sel = SubtitleSelection(method="subtitle_track", track=spa)
    src = SourceVideoRepository(db).set_subtitle_selection(
        src.id, sel.model_dump(mode="json"))

    q = _mock_q()
    handle_transcribe(_job(src.id, proj), q, pdeps)
    q.fail.assert_not_called()
    out = q.complete.call_args[0][1]
    assert out["method"] == "embedded_subtitles"
    assert out["track_id"] == "emb:1"
    assert out["segments"] >= 1

    art = ArtifactRepository(db).latest_for_source(
        src.id, ARTIFACT_KIND["transcribe"])
    assert art is not None
    doc = json.loads(Path(art.storage_path).read_text())
    assert "espanola" in doc["segments"][0]["text"]  # Spanish track won
    assert doc["model"] == "subtitle_track"
    assert art.meta["extraction_method"] == "embedded_subtitles"
    assert art.meta["track_id"] == "emb:1"
    assert art.meta["selection_auto"] is False


def test_transcribe_external_sidecar_auto(
        pdeps, db, proj, subbed_mkv, tmp_path) -> None:
    from shorts_factory.db.repos import ArtifactRepository
    from shorts_factory.pipeline.stages import ARTIFACT_KIND, handle_transcribe

    video = tmp_path / "sidecar-src.mkv"
    shutil.copy(subbed_mkv, video)
    # Remove embedded streams from the DETECTION view by using a plain
    # video + sidecar instead: register a copy whose probe still shows the
    # tracks is fine — sidecar must be selected explicitly below.
    (tmp_path / "sidecar-src.eng.srt").write_text(
        "1\n00:00:00,200 --> 00:00:01,200\nSidecar english text here\n")
    src = _seed_video(db, pdeps, video, proj)

    # Explicitly pick the sidecar (embedded tracks exist → no auto choice).
    from shorts_factory.db.repos import SourceVideoRepository
    from shorts_factory.subtitles.detect import SubtitleSelection, find_track

    tracks = detect_subtitle_tracks(src)
    side = find_track(tracks, "ext:sidecar-src.eng.srt")
    assert side is not None
    SourceVideoRepository(db).set_subtitle_selection(
        src.id,
        SubtitleSelection(method="subtitle_track", track=side)
        .model_dump(mode="json"))
    src = SourceVideoRepository(db).get(src.id)

    q = _mock_q()
    handle_transcribe(_job(src.id, proj), q, pdeps)
    q.fail.assert_not_called()
    out = q.complete.call_args[0][1]
    assert out["method"] == "external_subtitle"
    art = ArtifactRepository(db).latest_for_source(
        src.id, ARTIFACT_KIND["transcribe"])
    doc = json.loads(Path(art.storage_path).read_text())
    assert "Sidecar english text" in doc["segments"][0]["text"]


def test_transcribe_explicit_transcription_skips_tracks(
        pdeps, db, proj, subbed_mkv) -> None:
    from shorts_factory.db.repos import SourceVideoRepository
    from shorts_factory.pipeline.stages import handle_transcribe

    _FakeTranscriber.called = False
    src = _seed_video(db, pdeps, subbed_mkv, proj)
    SourceVideoRepository(db).set_subtitle_selection(src.id, {
        "method": "transcription", "auto": False, "track": None,
        "selected_at": _NOW.isoformat()})
    src = SourceVideoRepository(db).get(src.id)

    q = _mock_q()
    with patch("shorts_factory.pipeline.stages.FasterWhisperTranscriber",
               return_value=_FakeTranscriber()):
        handle_transcribe(_job(src.id, proj), q, pdeps)
    assert _FakeTranscriber.called, "whisper must run when chosen"
    q.fail.assert_not_called()
    assert q.complete.call_args[0][1]["skipped"] is False


def test_switch_from_cached_audio_to_hindi_subtitles(
        pdeps, db, proj, subbed_mkv, tmp_path) -> None:
    from shorts_factory.db.repos import SourceVideoRepository
    from shorts_factory.pipeline.stages import handle_transcribe

    video = tmp_path / "movie.mkv"
    shutil.copy(subbed_mkv, video)
    (tmp_path / "movie.hin.srt").write_text(
        "1\n00:00:00,200 --> 00:00:01,200\nनमस्ते दुनिया।\n", encoding="utf-8")
    src = _seed_video(db, pdeps, video, proj)
    sources = SourceVideoRepository(db)
    sources.set_subtitle_selection(src.id, {"method": "transcription", "auto": False})
    with patch("shorts_factory.pipeline.stages.FasterWhisperTranscriber",
               return_value=_FakeTranscriber()), patch(
                   "shorts_factory.pipeline.stages._checksum_ok", return_value=True):
        handle_transcribe(_job(src.id, proj), _mock_q(), pdeps)
        track = find_track(detect_subtitle_tracks(sources.get(src.id)), "ext:movie.hin.srt")
        assert track is not None
        sources.set_subtitle_selection(
            src.id, SubtitleSelection(method="subtitle_track", track=track).model_dump(mode="json"))
        q = _mock_q()
        handle_transcribe(_job(src.id, proj), q, pdeps)
    q.fail.assert_not_called()
    assert q.complete.call_args[0][1]["track_id"] == "ext:movie.hin.srt"
    artifact = pdeps.artifacts.latest_for_source(src.id, "transcript")
    assert "नमस्ते दुनिया।" in Path(artifact.storage_path).read_text(encoding="utf-8")


def test_transcribe_auto_broken_track_falls_back_to_whisper(
        pdeps, db, proj, subbed_mkv) -> None:
    """AUTO choice + extraction failure → whisper fallback (old behavior)."""
    from shorts_factory.db.repos import SourceVideoRepository
    from shorts_factory.pipeline.stages import handle_transcribe

    _FakeTranscriber.called = False
    src = _seed_video(db, pdeps, subbed_mkv, proj)
    # Claim a track that does not exist in the real file (stream 7).
    SourceVideoRepository(db).set_subtitle_selection(src.id, {
        "method": "subtitle_track", "auto": True,
        "track": {"id": "emb:7", "origin": "embedded", "stream_index": 7,
                  "codec": "subrip", "language": "eng",
                  "language_label": "English", "title": None,
                  "is_default": False, "is_forced": False,
                  "extractable": True, "label": "English — ghost"},
        "selected_at": _NOW.isoformat()})
    src = SourceVideoRepository(db).get(src.id)

    q = _mock_q()
    with patch("shorts_factory.pipeline.stages.FasterWhisperTranscriber",
               return_value=_FakeTranscriber()):
        handle_transcribe(_job(src.id, proj), q, pdeps)
    assert _FakeTranscriber.called, "auto choice must fall back silently"
    q.fail.assert_not_called()


def test_transcribe_explicit_broken_track_fails_loudly(
        pdeps, db, proj, subbed_mkv) -> None:
    """EXPLICIT choice + extraction failure → fail, never swap sources."""
    from shorts_factory.db.repos import SourceVideoRepository
    from shorts_factory.pipeline.stages import handle_transcribe

    _FakeTranscriber.called = False
    src = _seed_video(db, pdeps, subbed_mkv, proj)
    SourceVideoRepository(db).set_subtitle_selection(src.id, {
        "method": "subtitle_track", "auto": False,
        "track": {"id": "emb:9", "origin": "embedded", "stream_index": 9,
                  "codec": "subrip", "language": "eng",
                  "language_label": "English", "title": None,
                  "is_default": False, "is_forced": False,
                  "extractable": True, "label": "English — ghost"},
        "selected_at": _NOW.isoformat()})
    src = SourceVideoRepository(db).get(src.id)

    q = _mock_q()
    with patch("shorts_factory.pipeline.stages.FasterWhisperTranscriber",
               return_value=_FakeTranscriber()):
        handle_transcribe(_job(src.id, proj), q, pdeps)
    assert not _FakeTranscriber.called, "explicit choice must NOT whisper"
    q.complete.assert_not_called()
    q.fail.assert_called_once()
    assert "could not be extracted" in q.fail.call_args[0][1]
