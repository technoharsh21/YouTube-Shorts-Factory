"""OPT-IN real YouTube smoke test — DISABLED BY DEFAULT.

This is the only Phase 8 test that can talk to the real YouTube Data API.
It NEVER runs automatically. Enable deliberately (see PHASE_8_REPORT.md):

    SSF_REAL_YT_SMOKE=1 SSF_YT_CLIENT=google \
    SSF_YT_CLIENT_ID=... SSF_YT_CLIENT_SECRET=... SSF_YT_TOKEN_KEY=... \
    ../.venv/bin/python -m pytest tests/test_phase8_real_smoke.py -v -s -p no:cacheprovider

What it does (all REAL, nothing mocked):
1. builds the service against SSF_YT_CLIENT=google;
2. prints the OAuth consent URL — you open it in a browser, approve, and
   paste back the ?code=... value from the browser redirect;
3. exchanges the code, stores encrypted tokens, fetches YOUR channel;
4. generates a 1-second black MP4 with local FFmpeg;
5. uploads it as PRIVATE with a smoke-test title;
6. verifies the video ID and re-checks privacy/upload state via
   videos.list (YouTube's own view of the upload); then prompts y/N to
   DELETE the video again (videos.delete, part=id) — decline only if you
   want to keep it.

Never put real credentials in the repository or in pytest args files.
"""

from __future__ import annotations

import os

import pytest

_ENABLED = os.environ.get("SSF_REAL_YT_SMOKE", "").strip() == "1"
_GOOGLE = os.environ.get("SSF_YT_CLIENT", "fake") == "google"

pytestmark = pytest.mark.skipif(
    not (_ENABLED and _GOOGLE),
    reason="opt-in only: set SSF_REAL_YT_SMOKE=1 AND SSF_YT_CLIENT=google "
           "plus real SSF_YT_* credentials (see module docstring)",
)


def test_real_private_upload_roundtrip(tmp_path) -> None:
    """Human-in-the-loop consent → real private upload → verify → delete."""
    import subprocess

    from shorts_factory.config import Settings
    from shorts_factory.db.database import Database
    from shorts_factory.db.repos import (
        YouTubeConnectionRepository,
        YouTubeUploadRepository,
    )
    from shorts_factory.jobs.queue import JobQueue
    from shorts_factory.youtube.client import GoogleYouTubeClient
    from shorts_factory.youtube.keystore import TokenKeyStore
    from shorts_factory.youtube.service import YouTubeUploadService

    settings = Settings()  # real env: SSF_YT_* must be exported
    assert settings.yt_client == "google"

    db = Database(tmp_path / "smoke.db")
    db.migrate()
    queue = JobQueue(db)
    YouTubeConnectionRepository(db).ensure_singleton()
    svc = YouTubeUploadService(
        db=db, queue=queue, settings=settings,
        client=GoogleYouTubeClient(settings),
        upload_repo=YouTubeUploadRepository(db),
        conn_repo=YouTubeConnectionRepository(db),
        keystore=TokenKeyStore(
            settings, settings.resolved_db_path().parent / "secrets"),
    )

    # --- consent (interactive by necessity) ---
    auth_url = svc.connect_url()
    print(f"\nOPEN THIS URL AND APPROVE:\n{auth_url}\n")
    print("After approving, the browser lands on the local callback URL "
          "(may show connection error — that is fine).")
    code = input("Paste the ?code=... value: ").strip()
    state = auth_url.split("state=")[1].split("&")[0]
    conn = svc.complete_connect(code, state)
    print(f"Connected as: {conn['channel_title']} ({conn['channel_id']})")

    # --- 1s black video via local FFmpeg ---
    video = tmp_path / "smoke.mp4"
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i",
         "color=c=black:s=1080x1920:r=30:d=1",
         "-c:v", "libx264", "-preset", "ultrafast", str(video)],
        check=True, capture_output=True)

    # --- direct upload through the service client (no short in DB: this
    # smoke test verifies the REAL API contract, not the pipeline) ---
    from shorts_factory.youtube.model import UploadMetadata

    token = svc.get_access_token()
    meta = UploadMetadata(
        title="SSF smoke test (safe to delete)",
        privacy_status="private")
    body = meta.api_body(default_language=settings.yt_default_language)
    data = video.read_bytes()
    uri = svc.client.start_resumable_upload(token, body, len(data))
    result = svc.client.upload_chunk(token, uri, data, 0, len(data))
    assert result.done, "single-chunk upload should complete"
    video_id = result.video["id"]
    print(f"UPLOADED real private video: {video_id}")
    print(f"URL: https://www.youtube.com/watch?v={video_id}")

    # --- independent verification via videos.list (YouTube's own view) ---
    status = svc.client.get_video_status(token, video_id)
    print(f"YouTube reports: privacy={status.privacy_status} "
          f"upload={status.upload_status}")
    assert status.privacy_status == "private", \
        "uploaded video must be PRIVATE — never public"

    keep = input("Delete the video again? [y/N] ").strip().lower()
    if keep == "y":
        svc.client.delete_video(token, video_id)
        print("Deleted.")
    else:
        print("Left on the channel — delete manually.")
