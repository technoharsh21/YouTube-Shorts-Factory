"""CLI entrypoint to check and trigger pending YouTube uploads.

Can be run standalone, via bash script, or configured in Linux crontab (e.g. `*/5 * * * *`).
"""

from __future__ import annotations

import sys

from ..config import get_settings
from ..db.database import Database
from ..db.repos import YouTubeConnectionRepository, YouTubeUploadRepository
from ..jobs.queue import JobQueue
from ..youtube.fake import make_youtube_client
from ..youtube.keystore import TokenKeyStore
from ..youtube.schedule import now_utc
from ..youtube.service import YouTubeUploadService
from .main import poll_schedules_once


def check_and_upload_pending() -> int:
    settings = get_settings()
    db_path = settings.resolved_db_path()
    db = Database(db_path)
    db.migrate()

    queue = JobQueue(db, settings)
    keystore = TokenKeyStore(settings, db_path.parent / "secrets")
    conn_repo = YouTubeConnectionRepository(db)
    upload_repo = YouTubeUploadRepository(db)
    client = make_youtube_client(settings)

    service = YouTubeUploadService(
        db=db,
        settings=settings,
        queue=queue,
        keystore=keystore,
        conn_repo=conn_repo,
        upload_repo=upload_repo,
        client=client,
    )

    conn = conn_repo.get()
    status = conn.get("status") if conn else "disconnected"
    channel = conn.get("channel_title") if conn else "N/A"
    print(f"[check-pending] YouTube Connection: status={status}, channel={channel}")

    now = now_utc()
    enqueued = poll_schedules_once(service, settings)
    print(f"[check-pending] Checked at {now.isoformat()}: enqueued {enqueued} pending job(s).")
    return enqueued


def main() -> None:
    try:
        check_and_upload_pending()
    except Exception as exc:
        print(f"[check-pending] ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
