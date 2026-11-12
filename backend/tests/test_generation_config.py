"""Tests for the shared Generate Short configuration (GenerationConfig).

Covers the three layers the feature spans:

1. Unit — validation, requirements merge, Settings mapping, voice
   discovery/resolution.
2. API — the config is accepted on single/batch endpoints, persisted on the
   stored requirements, rejected (422) when unusable, preserved across
   regenerations, and part of batch idempotency.
3. E2E — two different configs on the SAME candidate produce different
   render fingerprints AND different MP4 bytes (real piper + real ffmpeg).
"""

from __future__ import annotations

import dataclasses
import hashlib
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from shorts_factory.api.main import create_app
from shorts_factory.config import Settings
from shorts_factory.generation import (
    GENERATION_KEY,
    GenerationConfig,
    GenerationConfigError,
    available_voices,
    generation_from_requirements,
    resolve_voice_model,
)

# Fixtures + harness live in the core E2E module (same tests dir).
from test_phase_core_e2e import fake_whisper, source6s  # noqa: F401

VOICE_A = "en_US-alpha-test"
VOICE_B = "en_US-beta-test"


def make_voices_dir(tmp_path: Path) -> Path:
    """Two fake Piper models on disk (content irrelevant — discovery is
    path-based)."""
    root = tmp_path / "voices"
    root.mkdir(parents=True, exist_ok=True)
    for vid in (VOICE_A, VOICE_B):
        (root / f"{vid}.onnx").write_bytes(b"\x00fake-onnx")
    return root


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "gen_config_test.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        piper_voices_dir=make_voices_dir(tmp_path),
        piper_model=str(make_voices_dir(tmp_path) / f"{VOICE_A}.onnx"),
    )
    base.update(overrides)
    return Settings(**base)


# ── 1. Unit: validation ──────────────────────────────────────────────────────


def test_duration_bounds_ordered() -> None:
    with pytest.raises(ValidationError):
        GenerationConfig(min_duration_s=60, max_duration_s=60)
    with pytest.raises(ValidationError):
        GenerationConfig(min_duration_s=90, max_duration_s=30)
    GenerationConfig(min_duration_s=15, max_duration_s=60)


def test_duration_short_cap() -> None:
    # A Short is ≤180s by definition; the form can't ask for more.
    with pytest.raises(ValidationError):
        GenerationConfig(max_duration_s=240)


def test_speech_rate_bounds() -> None:
    for bad in (0.4, 2.5):
        with pytest.raises(ValidationError):
            GenerationConfig(speech_rate=bad)
    GenerationConfig(speech_rate=1.5)


def test_volume_bounds() -> None:
    with pytest.raises(ValidationError):
        GenerationConfig(source_audio_volume=1.5)
    with pytest.raises(ValidationError):
        GenerationConfig(narration_audio_volume=2.5)


def test_unknown_preset_rejected_known_accepted() -> None:
    with pytest.raises(ValidationError):
        GenerationConfig(render_profile="no_such_style")
    GenerationConfig(render_profile="reference_matched")


# ── 1. Unit: requirements merge ──────────────────────────────────────────────


def test_merged_requirements_overwrites_and_stores() -> None:
    base = {
        "min_duration_s": 15.0,
        "max_duration_s": 60.0,
        "tone": "calm",
        "custom_instruction": "",
        "language": "en",
    }
    cfg = GenerationConfig(
        min_duration_s=20,
        max_duration_s=45,
        tone="hype",
        render_profile="clean_shorts",
        source_audio_volume=0.0,
    )
    merged = cfg.merged_requirements(base)
    assert merged["min_duration_s"] == 20
    assert merged["max_duration_s"] == 45
    assert merged["tone"] == "hype"
    # base untouched
    assert base["tone"] == "calm"
    stored = merged[GENERATION_KEY]
    assert stored["render_profile"] == "clean_shorts"
    assert stored["source_audio_volume"] == 0.0
    # unset fields stay absent → the server default keeps applying
    assert "narration_voice" not in stored
    assert "speech_rate" not in stored


def test_merged_requirements_single_bound_stays_coherent() -> None:
    base = {"min_duration_s": 15.0, "max_duration_s": 60.0}
    # Raising min above the current max bumps max (never past 179.9).
    m = GenerationConfig(min_duration_s=100).merged_requirements(base)
    assert m["min_duration_s"] == 100
    assert m["max_duration_s"] == 179.9
    assert m["min_duration_s"] < m["max_duration_s"] <= 180
    # Lowering max below the current min lowers min.
    m2 = GenerationConfig(max_duration_s=10).merged_requirements(base)
    assert m2["max_duration_s"] == 10
    assert m2["min_duration_s"] < 10


def test_generation_from_requirements_roundtrip() -> None:
    cfg = GenerationConfig(speech_rate=1.25, captions_enabled=False)
    reqs = cfg.merged_requirements({})
    parsed = generation_from_requirements(reqs)
    assert parsed == cfg
    assert generation_from_requirements({}) is None
    assert generation_from_requirements(None) is None
    # Corrupt stored rows fail LOUD (never a silent fallback to defaults).
    with pytest.raises(ValidationError):
        generation_from_requirements({GENERATION_KEY: {"speech_rate": 99}})


# ── 1. Unit: Settings mapping (the knobs that reach the render) ──────────────


def test_apply_to_empty_is_identity(tmp_path: Path) -> None:
    s = make_settings(tmp_path)
    assert GenerationConfig().apply_to(s) is s


def test_language_uses_installed_default_instead_of_hardcoded_voice(tmp_path: Path) -> None:
    s = make_settings(tmp_path)
    out = GenerationConfig(output_language="en").apply_to(s)
    assert out.piper_model == s.piper_model.resolve()
    with pytest.raises(GenerationConfigError, match="no installed narration voice"):
        GenerationConfig(output_language="ja").apply_to(s)
    original = GenerationConfig(
        output_language="ja", narration_preference="original_audio"
    ).apply_to(s)
    assert original.piper_model == s.piper_model


def test_apply_to_maps_every_field(tmp_path: Path) -> None:
    s = make_settings(tmp_path)
    cfg = GenerationConfig(
        render_profile="reference_matched",
        render_framing="smart",
        render_encoder="nvenc",
        captions_enabled=False,
        narration_voice=VOICE_B,
        speech_rate=1.5,
        source_audio_volume=0.4,
        narration_audio_volume=1.75,
        ai_director_enabled=False,
    )
    out = cfg.apply_to(s)
    assert out is not s
    assert out.render_profile == "reference_matched"
    assert out.render_framing == "smart"
    assert out.render_encoder == "nvenc"
    assert out.render_caption_override is False
    assert out.piper_model is not None and VOICE_B in str(out.piper_model)
    # A selected voice must re-derive its own sidecar config.
    assert out.piper_config is None
    assert out.piper_length_scale == round(1 / 1.5, 4)
    assert out.narration_words_per_minute == round(s.narration_words_per_minute * 1.5, 2)
    assert out.source_audio_volume == 0.4
    assert out.narration_audio_volume == 1.75
    assert out.ai_director_enabled is False
    # Original settings untouched (per-short copy only).
    assert s.render_caption_override is None
    assert str(s.piper_model).endswith(f"{VOICE_A}.onnx")


def test_caption_override_flips_the_preset(tmp_path: Path) -> None:
    from shorts_factory.render.profile import profile_from_settings

    s = make_settings(tmp_path, render_profile="captioned_shorts")
    assert profile_from_settings(s).caption_profile.enabled is True
    s_off = GenerationConfig(captions_enabled=False).apply_to(s)
    assert profile_from_settings(s_off).caption_profile.enabled is False
    # Legacy path (no preset): the override wins over the plain flag too.
    s_plain = make_settings(tmp_path, captions_enabled=False)
    s_on = GenerationConfig(captions_enabled=True).apply_to(s_plain)
    assert profile_from_settings(s_on).caption_profile.enabled is True


def test_preset_audio_override_preserves_ducking(tmp_path: Path) -> None:
    from shorts_factory.render.profile import profile_from_settings

    settings = make_settings(tmp_path, render_profile="story_drama")
    profile = profile_from_settings(GenerationConfig(source_audio_volume=0.25).apply_to(settings))
    assert profile.audio_mix.source_volume == 0.25
    assert profile.audio_mix.ducking is True


def test_custom_template_config_mapping(tmp_path: Path) -> None:
    from shorts_factory.render.profile import LayoutName, profile_from_settings

    s = make_settings(tmp_path)
    cfg = GenerationConfig(
        bg_template_id="tmpl-123",
        bg_window_x=50,
        bg_window_y=100,
        bg_window_w=980,
        bg_window_h=550,
    )
    applied = cfg.apply_to(s)
    assert applied.render_framing == "custom_template"
    assert applied.bg_template_id == "tmpl-123"
    assert applied.bg_window_x == 50
    assert applied.bg_window_y == 100
    assert applied.bg_window_w == 980
    assert applied.bg_window_h == 550

    prof = profile_from_settings(applied)
    assert prof.layout == LayoutName.CUSTOM_TEMPLATE


# ── 1. Unit: voice discovery / resolution ────────────────────────────────────


def test_available_voices_and_default_flag(tmp_path: Path) -> None:
    s = make_settings(tmp_path)
    voices = available_voices(s)
    assert [v.id for v in voices] == [VOICE_A, VOICE_B]
    assert [v.id for v in voices if v.is_default] == [VOICE_A]
    # VoiceInfo never leaks the server path through model_dump.
    assert "path" not in voices[0].model_dump()


def test_resolve_voice_unknown_and_traversal(tmp_path: Path) -> None:
    s = make_settings(tmp_path)
    assert resolve_voice_model(s, VOICE_B).id == VOICE_B
    with pytest.raises(GenerationConfigError):
        resolve_voice_model(s, "sierra-voice")
    with pytest.raises(GenerationConfigError):
        resolve_voice_model(s, "../../etc/passwd")


# ── 1. Unit: per-short settings reach the pipeline deps ──────────────────────


def test_effective_deps_swaps_settings_per_short(tmp_path: Path) -> None:
    from shorts_factory.pipeline.shorts import _effective_deps

    s = make_settings(tmp_path)
    deps = _FakeDeps(settings=s)
    plain = {"requirements": {}}
    assert _effective_deps(plain, deps) is deps

    cfg = GenerationConfig(source_audio_volume=0.9, render_profile="clean_shorts")
    configured = {"requirements": cfg.merged_requirements({})}
    out = _effective_deps(configured, deps)
    assert out is not deps
    assert out.settings.source_audio_volume == 0.9
    assert out.settings.render_profile == "clean_shorts"
    assert deps.settings.source_audio_volume == s.source_audio_volume


@dataclasses.dataclass
class _FakeDeps:
    settings: Settings


# ── 2. API ───────────────────────────────────────────────────────────────────


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(make_settings(tmp_path, ai_provider="mock"))
    with TestClient(app) as test_client:
        yield test_client


def _seed(client: TestClient) -> dict:
    """project → source (hashed) → completed run → ranked candidate."""
    from shorts_factory.api.routes import _db
    from shorts_factory.candidates.model import Candidate
    from shorts_factory.db.repos import (
        CandidateRepository,
        CandidateRunRepository,
        ProjectRepository,
        SourceVideoRepository,
    )

    assert _db is not None
    project = ProjectRepository(_db).create("gen-config api", storage_path="")
    src = SourceVideoRepository(_db).register(
        project_id=project.id, filename="src.mp4", storage_path="/nonexistent/src.mp4"
    )
    sha = "a" * 64
    with _db.connect() as conn:
        conn.execute("UPDATE source_videos SET sha256 = ? WHERE id = ?", (sha, src.id))
    reqs = {"count": 3, "min_duration_s": 5.0, "max_duration_s": 60.0, "language": "en", "tone": ""}
    from shorts_factory.media.hashing import stable_fingerprint

    runs = CandidateRunRepository(_db)
    run = runs.create(
        project_id=project.id,
        source_id=src.id,
        source_sha256=sha,
        requirements=reqs,
        requirements_fingerprint=stable_fingerprint(reqs),
    )
    runs.set_status(run["id"], "completed")
    CandidateRepository(_db).insert_many(
        [
            Candidate(
                candidate_id="cand-1",
                run_id=run["id"],
                project_id=project.id,
                source_id=src.id,
                source_sha256=sha,
                start_s=10.0,
                end_s=40.0,
                duration_s=30.0,
                transcript_segment_ids=["seg1"],
                text="hello",
                created_at=datetime.now(UTC),
                status="ranked",
                final_score=0.8,
                rank=1,
            )
        ]
    )
    return {
        "project_id": project.id,
        "source_id": src.id,
        "run_id": run["id"],
        "candidate_id": "cand-1",
    }


def test_config_options_endpoint(client: TestClient) -> None:
    res = client.get("/generation/config-options")
    assert res.status_code == 200
    body = res.json()
    names = {p["name"] for p in body["profiles"]}
    assert "reference_matched" in names and "captioned_shorts" in names
    ids = {v["id"] for v in body["voices"]}
    assert ids == {VOICE_A, VOICE_B}
    assert body["defaults"]["narration_voice"] == VOICE_A
    assert body["defaults"]["speech_rate"] == pytest.approx(
        1.0 / Settings(_env_file=None).piper_length_scale, abs=0.01
    )
    assert "render_profile" in body["defaults"]


def test_create_short_persists_config(client: TestClient) -> None:
    ids = _seed(client)
    res = client.post(
        "/shorts/",
        json={
            "candidate_id": ids["candidate_id"],
            "config": {
                "tone": "hype",
                "render_profile": "reference_matched",
                "speech_rate": 1.2,
                "source_audio_volume": 0.5,
            },
        },
    )
    assert res.status_code == 202, res.text
    req = res.json()["short"]["requirements"]
    assert req["tone"] == "hype"
    gen = req[GENERATION_KEY]
    assert gen["render_profile"] == "reference_matched"
    assert gen["speech_rate"] == 1.2
    assert gen["source_audio_volume"] == 0.5


def test_create_short_validates_and_persists_transition_selection(client: TestClient) -> None:
    ids = _seed(client)
    body = {"candidate_id": ids["candidate_id"]}
    bad = client.post("/shorts/", json={**body, "config": {"transition_selection": ["bad"]}})
    assert bad.status_code == 422
    bad_effect = client.post("/shorts/", json={**body, "config": {"effect_selection": ["bad"]}})
    assert bad_effect.status_code == 422
    good = client.post("/shorts/", json={
        **body, "config": {"transition_selection": ["fade", "dissolve"]},
    })
    assert good.status_code == 202, good.text
    assert good.json()["short"]["requirements"][GENERATION_KEY]["transition_selection"] == [
        "fade", "dissolve",
    ]


def test_create_short_rejects_bad_choices(client: TestClient) -> None:
    ids = _seed(client)
    base = {"candidate_id": ids["candidate_id"]}

    r = client.post("/shorts/", json={**base, "config": {"narration_voice": "ghost-voice"}})
    assert r.status_code == 422
    assert "ghost-voice" in r.text

    r = client.post("/shorts/", json={**base, "config": {"render_profile": "not_a_style"}})
    assert r.status_code == 422

    # candidate window (30s) outside the requested range
    r = client.post("/shorts/", json={**base, "config": {"min_duration_s": 45.0}})
    assert r.status_code == 422
    assert "outside" in r.text

    # server default (no config) still works
    r = client.post("/shorts/", json=base)
    assert r.status_code == 202


def test_regenerate_preserves_generation_config(client: TestClient) -> None:
    ids = _seed(client)
    r = client.post(
        "/shorts/",
        json={
            "candidate_id": ids["candidate_id"],
            "config": {"render_profile": "clean_shorts", "narration_audio_volume": 1.5},
        },
    )
    assert r.status_code == 202
    short_id = r.json()["short"]["id"]

    r2 = client.post(f"/shorts/{short_id}/regenerate", json={"requested_changes": "punchier hook"})
    assert r2.status_code == 202, r2.text
    gen = r2.json()["short"]["requirements"][GENERATION_KEY]
    assert gen["render_profile"] == "clean_shorts"
    assert gen["narration_audio_volume"] == 1.5


def test_batch_persists_config_and_fingerprint_identity(client: TestClient) -> None:
    ids = _seed(client)
    body = {
        "source_id": ids["source_id"],
        "run_id": ids["run_id"],
        "count": 2,
        "requirements": {},
        "config": {"render_profile": "captioned_shorts", "speech_rate": 1.1},
    }

    r1 = client.post("/batches/", json=body)
    assert r1.status_code == 201, r1.text
    batch = r1.json()["batch"]
    assert batch["requirements"][GENERATION_KEY]["render_profile"] == "captioned_shorts"
    assert batch["requirements"]["generation"]["speech_rate"] == 1.1

    # Exact repeat → same batch (idempotent).
    r2 = client.post("/batches/", json=body)
    assert r2.status_code == 201
    assert r2.json()["batch"]["id"] == batch["id"]

    # Same content, DIFFERENT style → must NOT fold onto the old batch.
    body2 = {**body, "config": {"render_profile": "clean_shorts", "speech_rate": 1.1}}
    r3 = client.post("/batches/", json=body2)
    assert r3.status_code == 201
    assert r3.json()["batch"]["id"] != batch["id"]


def test_episode_recap_config_lands_without_duration(client: TestClient, tmp_path: Path) -> None:
    """Recap duration is owned by duration_s; the rest of the form applies."""
    from shorts_factory.api.routes import _db
    from shorts_factory.db.repos import (
        ProjectRepository,
        SourceVideoRepository,
    )

    assert _db is not None
    project = ProjectRepository(_db).create("recap cfg", storage_path="")
    src = SourceVideoRepository(_db).register(
        project_id=project.id, filename="ep.mp4", storage_path="/nonexistent/ep.mp4"
    )
    with _db.connect() as conn:
        conn.execute(
            "UPDATE source_videos SET sha256 = ?, duration_s = ? WHERE id = ?",
            ("b" * 64, 1200.0, src.id),
        )
    from shorts_factory.media.transcript import (
        TranscriptDocument,
        TranscriptSegment,
    )

    doc = TranscriptDocument(
        source_sha256="b" * 64,
        source_duration_s=1200.0,
        language="en",
        language_probability=0.99,
        created_at=datetime.now(UTC),
        segments=[TranscriptSegment(id="s1", start=5.0, end=15.0, text="Something happens early.")],
    )
    trans_path = (
        tmp_path / "media" / "projects" / project.id / "analysis" / f"{src.id}.transcript.json"
    )
    trans_path.parent.mkdir(parents=True, exist_ok=True)
    trans_path.write_text(doc.model_dump_json(), encoding="utf-8")
    from shorts_factory.api.routes import _db as db2
    from shorts_factory.db.repos import ArtifactRepository

    ArtifactRepository(db2).record(
        kind="transcript",
        storage_path=str(trans_path),
        project_id=project.id,
        source_id=src.id,
        checksum_sha256="c" * 64,
        size_bytes=len(trans_path.read_bytes()),
        meta={"stage": "transcribe"},
    )

    r = client.post(
        f"/sources/{src.id}/episode-recap",
        json={
            "duration_s": 80.0,
            "config": {
                "render_profile": "episode_recap",
                "narration_voice": VOICE_B,
                "min_duration_s": 999,
            },  # ignored (duration owned by s)
        },
    )
    # min_duration_s=999 fails the ≤180 cap → 422 from pydantic.
    assert r.status_code == 422

    r = client.post(
        f"/sources/{src.id}/episode-recap",
        json={
            "duration_s": 80.0,
            "config": {"render_profile": "episode_recap", "narration_voice": VOICE_B},
        },
    )
    assert r.status_code == 202, r.text
    req = r.json()["short"]["requirements"]
    gen = req[GENERATION_KEY]
    assert gen["narration_voice"] == VOICE_B
    assert "min_duration_s" not in gen  # duration stripped for recaps
    assert req["target_duration_s"] == 80.0


# ── 3. E2E: the selected config changes the ACTUAL MP4 ───────────────────────


def test_different_configs_produce_different_mp4s(
    tmp_path: Path,
    source6s: Path,  # noqa: F811 — pytest fixture argument
    fake_whisper: None,  # noqa: F811 — fixtures
) -> None:
    """Same candidate, two configs → different render fingerprints AND
    different MP4 bytes. Real piper + real FFmpeg through the real pipeline.
    """
    from shorts_factory.db.repos import CandidateRunRepository, ShortRepository
    from shorts_factory.pipeline.shorts import enqueue_short
    from test_phase_core_e2e import _drain, run_flow

    ctx = run_flow(tmp_path / "flow", source6s)  # baseline flow
    shorts_repo = ShortRepository(ctx.db)
    first = shorts_repo.get(ctx.short_ids[0])
    assert first is not None
    run = CandidateRunRepository(ctx.db).get(first["run_id"])
    base_req = run["requirements"]

    def configured_short(volume: float) -> str:
        req = GenerationConfig(source_audio_volume=volume).merged_requirements(base_req)
        row = shorts_repo.create(
            project_id=ctx.project_id,
            source_id=ctx.source_id,
            candidate_id=first["candidate_id"],
            run_id=first["run_id"],
            requirements=req,
        )
        enqueue_short(ctx.queue, row)
        return row["id"]

    id_a = configured_short(0.0)  # source audio fully muted
    id_b = configured_short(1.0)  # source audio at full level
    _drain(ctx)

    a = shorts_repo.get(id_a)
    b = shorts_repo.get(id_b)
    assert a["status"] == "completed", a.get("error")
    assert b["status"] == "completed", b.get("error")
    out_a, out_b = Path(a["output_path"]), Path(b["output_path"])
    assert out_a.is_file() and out_b.is_file()

    def sha(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()

    # The fingerprints see the difference…
    assert a["render_fingerprint"] != b["render_fingerprint"]
    # …and so does the actual delivered MP4.
    assert sha(out_a) != sha(out_b)
    # Stored config survived on the short itself.
    assert a["requirements"][GENERATION_KEY]["source_audio_volume"] == 0.0


def test_no_config_flow_still_default(
    tmp_path: Path,
    source6s: Path,  # noqa: F811 — pytest fixture argument
    fake_whisper: None,  # noqa: F811 — fixtures
) -> None:
    """Sanity guard: with no config anywhere the flow completes exactly as
    before (defaults untouched)."""
    from test_phase_core_e2e import run_flow  # noqa: F401  (fixture source)

    ctx = run_flow(tmp_path / "flow-default", source6s)
    from shorts_factory.db.repos import ShortRepository

    for sid in ctx.short_ids:
        row = ShortRepository(ctx.db).get(sid)
        assert row["status"] == "completed"
        assert GENERATION_KEY not in (row.get("requirements") or {})
        assert row["output_path"] and Path(row["output_path"]).is_file()


# ── 5. Output language + voice language metadata (multi-language narration) ──


def test_output_language_merges_into_requirements() -> None:
    cfg = GenerationConfig(output_language="hi")
    merged = cfg.merged_requirements({"language": "en"})
    assert merged["language"] == "hi"
    assert merged[GENERATION_KEY]["output_language"] == "hi"
    # Unset keeps stored requirements untouched (byte-identical old flows).
    plain = GenerationConfig().merged_requirements({"language": "en"})
    assert plain["language"] == "en"
    assert "output_language" not in plain[GENERATION_KEY]
    for bad in ("HINDI!", "englishx", "h"):
        with pytest.raises(ValidationError):
            GenerationConfig(output_language=bad)


def test_voice_language_and_quality(tmp_path: Path) -> None:
    import json as _json

    root = tmp_path / "voices2"
    root.mkdir()
    (root / "hi_IN-priya-medium.onnx").write_bytes(b"\x00" * 2048)
    (root / "hi_IN-priya-medium.onnx.json").write_text(
        _json.dumps({"language": "hi_IN", "audio": {"speaker": {"name": "priya"}}})
    )
    (root / "und_SID-nameless-low.onnx").write_bytes(b"\x00" * 2048)
    s = Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "t.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
        piper_voices_dir=root,
    )
    voices = {v.id: v for v in available_voices(s)}
    assert voices["hi_IN-priya-medium"].language == "hi"
    assert voices["hi_IN-priya-medium"].quality == "medium"
    assert "priya" in voices["hi_IN-priya-medium"].label
    # No sidecar → id-prefix fallback for language, suffix for quality.
    assert voices["und_SID-nameless-low"].language == "und"
    assert voices["und_SID-nameless-low"].quality == "low"


def _upload_voice(
    client: TestClient,
    vid: str = "hi_IN-up-medium",
    *,
    sidecar: bool = True,
    bad_name: bool = False,
    params: dict | None = None,
):
    onnx = b"\x00" * 4096
    files = {"model_file": (f"{vid}.onnx", onnx, "application/octet-stream")}
    if sidecar:
        import json as _json

        cfg = _json.dumps({"language": "hi_IN", "audio": {"speaker": {"name": vid}}})
        cfg_name = "mismatch.onnx.json" if bad_name else f"{vid}.onnx.json"
        files["config_file"] = (cfg_name, cfg.encode(), "application/json")
    return client.post("/render/voices", files=files, params=params or {})


def test_voice_upload_endpoint(client: TestClient) -> None:
    res = _upload_voice(client)
    assert res.status_code == 201, res.text
    body = res.json()
    assert body["id"] == "hi_IN-up-medium"
    assert body["language"] == "hi" and body["quality"] == "medium"
    ids = {v["id"] for v in client.get("/render/voices").json()}
    assert "hi_IN-up-medium" in ids
    langs = {lang["code"] for lang in client.get("/generation/config-options").json()["languages"]}
    assert {"en", "hi"} <= langs
    # Collision without replace is rejected; with replace it works.
    assert _upload_voice(client).status_code == 422
    assert _upload_voice(client, params={"replace": "true"}).status_code == 201
    # Wrong extension → 422 and nothing installed.
    bad = client.post(
        "/render/voices", files={"model_file": ("evil.txt", b"x" * 4096, "text/plain")}
    )
    assert bad.status_code == 422
    assert "evil" not in {v["id"] for v in client.get("/render/voices").json()}
    # Mismatched sidecar name → 422, model not left behind.
    mismatch = _upload_voice(client, vid="hi_IN-mismatch-medium", bad_name=True)
    assert mismatch.status_code == 422
    assert "hi_IN-mismatch-medium" not in {v["id"] for v in client.get("/render/voices").json()}
    # Traversal in the filename is sanitised to the basename, never written
    # outside the voices dir.
    trav = client.post(
        "/render/voices",
        files={"model_file": ("../../../evil2.onnx", b"\x00" * 4096, "application/octet-stream")},
    )
    assert trav.status_code == 201
    assert trav.json()["id"] == "evil2"
    # Empty/truncated model → 422.
    tiny = client.post("/render/voices", files={"model_file": ("tiny.onnx", b"x", "x")})
    assert tiny.status_code == 422


def test_config_options_lists_languages(client: TestClient) -> None:
    body = client.get("/generation/config-options").json()
    assert any(lang["code"] == "en" and lang["label"] == "English" for lang in body["languages"])
    assert body["defaults"]["output_language"] == "en"


def test_generation_config_framing_and_skip() -> None:
    from shorts_factory.render.profile import LayoutName, profile_from_settings

    cfg = GenerationConfig(
        intro_skip_s=12.0,
        outro_skip_s=8.0,
        render_framing="presentation",
    )
    reqs = cfg.merged_requirements({"min_duration_s": 15.0, "max_duration_s": 60.0})
    assert reqs["intro_skip_s"] == 12.0
    assert reqs["outro_skip_s"] == 8.0

    s = cfg.apply_to(Settings(_env_file=None))
    assert s.render_framing == "presentation"
    prof = profile_from_settings(s)
    assert prof.layout is LayoutName.PRESENTATION

    # Test other framing choices
    for framing, expected_layout in [
        ("full_bleed", LayoutName.FULL_BLEED),
        ("top_bottom", LayoutName.TOP_BOTTOM),
        ("centered", LayoutName.CENTERED),
        ("smart", LayoutName.SMART),
    ]:
        c = GenerationConfig(render_framing=framing)
        st = c.apply_to(Settings(_env_file=None))
        p = profile_from_settings(st)
        assert p.layout is expected_layout


def test_effective_short_duration_adapts_for_all_narrated_shorts(tmp_path: Path) -> None:
    import wave

    from shorts_factory.candidates.model import Candidate
    from shorts_factory.pipeline.shorts import _get_effective_recap_duration

    wav_file = tmp_path / "tts.wav"
    with wave.open(str(wav_file), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        # Write 20.0 seconds of audio = 320,000 frames
        w.writeframes(b"\x00\x00" * 320000)

    class FakeArtifact:
        storage_path = str(wav_file)

        def is_file(self):
            return True

        def __str__(self):
            return str(wav_file)

    class FakeArtifactRepo:
        def list_for_source(self, sid):
            return []

        def latest_for_source(self, sid, kind):
            return None

    class FakeDeps:
        artifacts = FakeArtifactRepo()

    deps = FakeDeps()

    # Short with candidate duration 31.0s, generation_method = "episode_recap"
    recap_cand = Candidate(
        candidate_id="cand_recap",
        run_id="run_1",
        project_id="proj_1",
        source_id="src_1",
        source_sha256="a" * 64,
        start_s=0.0,
        end_s=31.0,
        duration_s=31.0,
        transcript_segment_ids=["s1"],
        generation_method="episode_recap",
        created_at=datetime.now(UTC),
    )

    # Transcript-window scene clip with a 31-second candidate duration.
    moment_cand = Candidate(
        candidate_id="cand_moment",
        run_id="run_1",
        project_id="proj_1",
        source_id="src_1",
        source_sha256="a" * 64,
        start_s=0.0,
        end_s=31.0,
        duration_s=31.0,
        transcript_segment_ids=["s1"],
        generation_method="transcript_window",
        created_at=datetime.now(UTC),
    )

    short = {
        "id": "short_1",
        "source_id": "src_1",
        "tts_fingerprint": "tts_fp_1",
    }

    # Monkeypatch _artifact_for to return fake TTS WAV
    from shorts_factory.pipeline import shorts as smod

    orig_artifact_for = smod._artifact_for
    try:
        smod._artifact_for = lambda src_id, kind, d, fingerprint=None: FakeArtifact()
        # Narration trims the video tail to 20.0s + 0.4s = 20.4s.
        eff_dur_recap = _get_effective_recap_duration(short, recap_cand, deps)
        assert abs(eff_dur_recap - 20.4) < 0.05

        eff_dur_moment = _get_effective_recap_duration(short, moment_cand, deps)
        assert abs(eff_dur_moment - 20.4) < 0.05

        # Un-narrated Short (original dialogue only): preserves full candidate scene (31.0s)
        unnarrated_short = {"id": "short_unnarrated", "source_id": "src_1", "tts_fingerprint": None}
        eff_dur_unnarrated = _get_effective_recap_duration(unnarrated_short, moment_cand, deps)
        assert abs(eff_dur_unnarrated - 31.0) < 0.05
    finally:
        smod._artifact_for = orig_artifact_for


def test_smart_framing_layout_and_fallback_to_centered() -> None:
    from shorts_factory.config import Settings
    from shorts_factory.generation import GenerationConfig
    from shorts_factory.render.layouts import build_filter_graph
    from shorts_factory.render.profile import LayoutName, profile_from_settings
    from shorts_factory.render.vertical import RenderConfig

    # 1. Config applies smart framing layout to profile
    cfg = GenerationConfig(render_framing="smart")
    settings = cfg.apply_to(Settings())
    prof = profile_from_settings(settings)
    assert prof.layout is LayoutName.SMART

    # 2. Verify filter graph for SMART layout with plan=None builds centered blurred background,
    # NOT full_bleed crop=w:h
    graph = build_filter_graph(RenderConfig(), LayoutName.SMART, None, None)
    assert "gblur" in graph
    assert "scale=1080:-2" in graph
    assert "flags=lanczos,crop=1080:1920" not in graph


def test_original_audio_generation_config(client: TestClient) -> None:
    from shorts_factory.candidates.requirements import ShortRequirements
    from shorts_factory.generation import GenerationConfig

    # 1. GenerationConfig supports narration_preference
    cfg = GenerationConfig(
        narration_preference="original_audio",
        source_audio_volume=1.0,
        narration_audio_volume=0.0,
        bgm_volume=0.08,
    )
    reqs = ShortRequirements()
    merged = cfg.merged_requirements(reqs)
    assert merged["narration_preference"] == "original_audio"

    # 2. Endpoint accepts narration_preference
    ids = _seed(client)
    r = client.post(
        "/shorts/",
        json={
            "candidate_id": ids["candidate_id"],
            "config": {
                "narration_preference": "original_audio",
                "source_audio_volume": 1.0,
                "narration_audio_volume": 0.0,
                "bgm_volume": 0.08,
            },
        },
    )
    assert r.status_code == 202
    short_reqs = r.json()["short"]["requirements"]
    assert short_reqs["narration_preference"] == "original_audio"
    assert short_reqs["generation"]["narration_preference"] == "original_audio"
    assert short_reqs["generation"]["source_audio_volume"] == 1.0
    assert short_reqs["generation"]["narration_audio_volume"] == 0.0
    assert short_reqs["generation"]["bgm_volume"] == 0.08
