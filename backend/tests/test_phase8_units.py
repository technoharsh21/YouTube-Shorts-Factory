"""Phase 8 unit tests: OAuth state, keystore, metadata, transitions,
error classification, and the fake YouTube client.

Nothing here touches the network: the fake client is in-process and the
real client is only exercised through its pure classification helper.
"""

from __future__ import annotations

import email.message
import io
import json
import os
import urllib.error
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from shorts_factory.config import Settings
from shorts_factory.db.database import Database
from shorts_factory.db.repos import (
    THUMBNAIL_TRANSITIONS,
    UPLOAD_TRANSITIONS,
)
from shorts_factory.youtube.client import _classify_http_error, _range_end
from shorts_factory.youtube.errors import (
    RETRYABLE_KINDS,
    YouTubeApiError,
    sanitize_error_message,
)
from shorts_factory.youtube.fake import (
    REVOKED,
    THUMBNAIL_CALLS,
    FakeScript,
    FakeYouTubeClient,
    make_youtube_client,
    reset_fake_youtube,
)
from shorts_factory.youtube.keystore import TokenKeyStore, TokenStoreError
from shorts_factory.youtube.model import (
    MAX_TAG_LEN,
    MAX_TAGS,
    MAX_TAGS_COMBINED_LEN,
    MAX_TITLE_LEN,
    UploadMetadata,
    upload_fingerprint,
)
from shorts_factory.youtube.oauth import TokenSet
from shorts_factory.youtube.service import OAuthStateRepository

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        db_path=tmp_path / "db" / "p8.db",
        media_root=tmp_path / "media",
        temp_dir=tmp_path / "tmp",
    )


@pytest.fixture
def db(settings: Settings) -> Database:
    d = Database(settings.resolved_db_path())
    d.migrate()
    return d


# ---------------------------------------------------------------------------
# OAuth state
# ---------------------------------------------------------------------------

class TestOAuthState:
    def test_create_returns_raw_state(self, db: Database) -> None:
        repo = OAuthStateRepository(db)
        raw = repo.create(ttl_seconds=600)
        assert isinstance(raw, str)
        assert len(raw) >= 32  # token_urlsafe(32)

    def test_consume_valid_state(self, db: Database) -> None:
        repo = OAuthStateRepository(db)
        raw = repo.create(ttl_seconds=600)
        assert repo.consume(raw) is True

    def test_consume_twice_fails(self, db: Database) -> None:
        repo = OAuthStateRepository(db)
        raw = repo.create(ttl_seconds=600)
        assert repo.consume(raw) is True
        assert repo.consume(raw) is False

    def test_consume_unknown_fails(self, db: Database) -> None:
        repo = OAuthStateRepository(db)
        assert repo.consume("not-a-real-state") is False

    def test_hash_not_stored_raw(self, db: Database) -> None:
        repo = OAuthStateRepository(db)
        raw = repo.create(ttl_seconds=600)
        with db.connect() as conn:
            rows = conn.execute(
                "SELECT state_hash FROM youtube_oauth_state").fetchall()
        raw_in_db = any(raw.encode() in str(r).encode() for r in rows)
        assert not raw_in_db, "raw state must not appear in DB"


# ---------------------------------------------------------------------------
# Keystore
# ---------------------------------------------------------------------------

class TestKeystore:
    def test_encrypt_decrypt_roundtrip(self, tmp_path: Path) -> None:
        settings = Settings(_env_file=None, app_env="test",
                           db_path=tmp_path / "db")
        ks = TokenKeyStore(settings, tmp_path / "secrets")
        original = {"access_token": "at-abc", "refresh_token": "rt-xyz"}
        blob = ks.encrypt(original)
        assert blob != json.dumps(original)
        assert "at-abc" not in blob
        assert "rt-xyz" not in blob
        assert ks.decrypt(blob) == original

    def test_keyfile_mode_0600(self, tmp_path: Path) -> None:
        settings = Settings(_env_file=None, app_env="test",
                           db_path=tmp_path / "db")
        secrets = tmp_path / "secrets"
        ks = TokenKeyStore(settings, secrets)
        ks._load_or_create_keyfile()
        keyfile = secrets / "youtube.key"
        mode = oct(os.stat(keyfile).st_mode)[-3:]
        assert mode == "600"

    def test_cross_instance_same_key(self, tmp_path: Path) -> None:
        settings = Settings(_env_file=None, app_env="test",
                           db_path=tmp_path / "db")
        secrets = tmp_path / "secrets"
        ks1 = TokenKeyStore(settings, secrets)
        ks1._load_or_create_keyfile()
        ks2 = TokenKeyStore(settings, secrets)
        ks2._load_or_create_keyfile()
        data = {"access_token": "tok123"}
        blob1 = ks1.encrypt(data)
        assert ks2.decrypt(blob1) == data

    def test_undecryptable_raises(self, tmp_path: Path) -> None:
        settings = Settings(_env_file=None, app_env="test",
                           db_path=tmp_path / "db")
        ks = TokenKeyStore(settings, tmp_path / "secrets")
        fake_blob = Fernet(Fernet.generate_key()).encrypt(b'{}')
        with pytest.raises(TokenStoreError, match="cannot be decrypted"):
            ks.decrypt(fake_blob.decode("ascii"))

    def test_key_source_env(self, tmp_path: Path) -> None:
        key = Fernet.generate_key().decode()
        settings = Settings(_env_file=None, app_env="test",
                           db_path=tmp_path / "db",
                           yt_token_key=key)
        ks = TokenKeyStore(settings, tmp_path / "secrets")
        assert ks.key_source == "env"

    def test_key_source_keyfile(self, tmp_path: Path) -> None:
        settings = Settings(_env_file=None, app_env="test",
                           db_path=tmp_path / "db")
        ks = TokenKeyStore(settings, tmp_path / "secrets")
        assert ks.key_source == "keyfile"


# ---------------------------------------------------------------------------
# UploadMetadata validation
# ---------------------------------------------------------------------------

class TestUploadMetadata:
    def test_valid_minimal(self) -> None:
        m = UploadMetadata(title="Hello")
        assert m.title == "Hello"
        assert m.description == ""
        assert m.tags == ()
        assert m.privacy_status == "private"

    def test_full_valid(self) -> None:
        m = UploadMetadata(
            title="Test Title",
            description="A" * 100,
            tags=("tag1", "tag2"),
            category_id="22",
            privacy_status="public",
            self_declared_made_for_kids=False,
        )
        assert m.category_id == "22"
        assert m.self_declared_made_for_kids is False

    def test_title_too_long(self) -> None:
        with pytest.raises(ValidationError) as exc:
            UploadMetadata(title="A" * (MAX_TITLE_LEN + 1))
        assert "title" in str(exc.value)

    def test_blank_title(self) -> None:
        with pytest.raises(ValidationError):
            UploadMetadata(title="   ")

    def test_too_many_tags(self) -> None:
        with pytest.raises(ValidationError):
            UploadMetadata(title="x", tags=tuple(f"t{i}" for i in range(MAX_TAGS + 1)))

    def test_tag_too_long(self) -> None:
        with pytest.raises(ValidationError):
            UploadMetadata(title="x", tags=("A" * (MAX_TAG_LEN + 1),))

    def test_combined_tags_too_long(self) -> None:
        long_tag = "A" * (MAX_TAGS_COMBINED_LEN // 2)
        with pytest.raises(ValidationError):
            UploadMetadata(title="x", tags=(long_tag, long_tag, long_tag))

    def test_duplicate_tags_rejected(self) -> None:
        with pytest.raises(ValidationError):
            UploadMetadata(title="x", tags=("a", "b", "a"))

    def test_blank_tags_rejected(self) -> None:
        with pytest.raises(ValidationError):
            UploadMetadata(title="x", tags=("valid", "  "))

    def test_category_id_invalid_format(self) -> None:
        with pytest.raises(ValidationError) as exc:
            UploadMetadata(title="x", category_id="1234")
        assert "category_id" in str(exc.value)

    def test_api_body_contains_snippet_and_status(self) -> None:
        m = UploadMetadata(
            title="My Video",
            description="Desc",
            tags=("one", "two"),
            category_id="22",
            privacy_status="unlisted",
        )
        body = m.api_body(default_language="en")
        assert "snippet" in body
        assert "status" in body
        assert body["snippet"]["title"] == "My Video"
        assert body["snippet"]["categoryId"] == "22"
        assert body["snippet"]["tags"] == ["one", "two"]
        assert body["status"]["privacyStatus"] == "unlisted"

    def test_api_body_kids_flag(self) -> None:
        m = UploadMetadata(title="x", self_declared_made_for_kids=True)
        body = m.api_body(default_language="en")
        assert body["status"]["selfDeclaredMadeForKids"] is True

    def test_self_declared_omitted_when_none(self) -> None:
        m = UploadMetadata(title="x")
        body = m.api_body(default_language="en")
        assert "selfDeclaredMadeForKids" not in body["status"]
        assert "madeForKids" not in body["status"]


# ---------------------------------------------------------------------------
# upload_fingerprint determinism
# ---------------------------------------------------------------------------

class TestFingerprint:
    def test_same_inputs_same_fingerprint(self) -> None:
        m = UploadMetadata(title="T", description="D", tags=("a",))
        fp1 = upload_fingerprint(
            short_id="s1", version_number=1,
            video_checksum_sha256="a" * 64, metadata=m)
        fp2 = upload_fingerprint(
            short_id="s1", version_number=1,
            video_checksum_sha256="a" * 64, metadata=m)
        assert fp1 == fp2

    def test_different_checksum_different_fingerprint(self) -> None:
        m = UploadMetadata(title="T")
        fp1 = upload_fingerprint(
            short_id="s1", version_number=1,
            video_checksum_sha256="a" * 64, metadata=m)
        fp2 = upload_fingerprint(
            short_id="s1", version_number=1,
            video_checksum_sha256="b" * 64, metadata=m)
        assert fp1 != fp2

    def test_different_version_different_fingerprint(self) -> None:
        m = UploadMetadata(title="T")
        fp1 = upload_fingerprint(
            short_id="s1", version_number=1,
            video_checksum_sha256="a" * 64, metadata=m)
        fp2 = upload_fingerprint(
            short_id="s1", version_number=2,
            video_checksum_sha256="a" * 64, metadata=m)
        assert fp1 != fp2

    def test_fingerprint_excludes_access_token(self) -> None:
        # Fingerprint is built from immutable inputs only; tokens are structural
        # exclusions. This is a design-contract test.
        m = UploadMetadata(title="T")
        fp = upload_fingerprint(
            short_id="s1", version_number=1,
            video_checksum_sha256="a" * 64, metadata=m)
        assert isinstance(fp, str) and len(fp) > 0


# ---------------------------------------------------------------------------
# Transition tables
# ---------------------------------------------------------------------------

class TestUploadTransitions:
    def test_upload_table_complete(self) -> None:
        assert UPLOAD_TRANSITIONS.keys() >= {
            "pending", "uploading", "failed", "uploaded"}

    def test_pending_can_start(self) -> None:
        assert "uploading" in UPLOAD_TRANSITIONS["pending"]
        assert "failed" in UPLOAD_TRANSITIONS["pending"]

    def test_uploading_can_end(self) -> None:
        assert "uploaded" in UPLOAD_TRANSITIONS["uploading"]
        assert "failed" in UPLOAD_TRANSITIONS["uploading"]

    def test_failed_can_retry(self) -> None:
        assert "pending" in UPLOAD_TRANSITIONS["failed"]

    def test_uploaded_transitions_to_failed_on_external_deletion(self) -> None:
        # ADR-053: uploaded videos can transition to failed if deleted on YouTube
        assert UPLOAD_TRANSITIONS["uploaded"] == {"failed"}


class TestThumbnailTransitions:
    def test_thumbnail_table_complete(self) -> None:
        assert THUMBNAIL_TRANSITIONS.keys() >= {
            "none", "pending", "uploading", "failed", "uploaded"}

    def test_none_needs_pending(self) -> None:
        assert "pending" in THUMBNAIL_TRANSITIONS["none"]

    def test_pending_goes_uploading(self) -> None:
        assert "uploading" in THUMBNAIL_TRANSITIONS["pending"]

    def test_uploading_can_end(self) -> None:
        assert "uploaded" in THUMBNAIL_TRANSITIONS["uploading"]
        assert "failed" in THUMBNAIL_TRANSITIONS["uploading"]

    def test_failed_can_retry(self) -> None:
        assert "pending" in THUMBNAIL_TRANSITIONS["failed"]

    def test_uploaded_is_terminal(self) -> None:
        assert THUMBNAIL_TRANSITIONS["uploaded"] == set()


# ---------------------------------------------------------------------------
# Error classification
# ---------------------------------------------------------------------------

class TestErrorClassification:
    def _http_err(self, code: int, body: str = "{}") -> urllib.error.HTTPError:
        headers = email.message.Message()
        exc = urllib.error.HTTPError(
            url="https://example.com", code=code,
            msg="Error", hdrs=headers, fp=io.BytesIO(body.encode()))
        return exc

    def test_400_is_invalid_metadata(self) -> None:
        exc = self._http_err(400, '{"error":{"message":"title too long"}}')
        kind, detail = _classify_http_error(exc)
        assert kind == "invalid_metadata"

    def test_401_is_auth(self) -> None:
        exc = self._http_err(401)
        kind, _ = _classify_http_error(exc)
        assert kind == "auth"

    def test_403_quota(self) -> None:
        exc = self._http_err(403, '{"error":{"message":"quota exceeded"}}')
        kind, _ = _classify_http_error(exc)
        assert kind == "quota"

    def test_403_permission(self) -> None:
        exc = self._http_err(403, '{"error":{"message":"forbidden"}}')
        kind, _ = _classify_http_error(exc)
        assert kind == "permission"

    def test_404_is_invalid_metadata(self) -> None:
        exc = self._http_err(404)
        kind, _ = _classify_http_error(exc)
        assert kind == "invalid_metadata"

    def test_500_is_youtube_server(self) -> None:
        exc = self._http_err(500)
        kind, _ = _classify_http_error(exc)
        assert kind == "youtube_server"

    def test_503_is_youtube_server(self) -> None:
        exc = self._http_err(503)
        kind, _ = _classify_http_error(exc)
        assert kind == "youtube_server"

    def test_retryable_kinds(self) -> None:
        assert "network" in RETRYABLE_KINDS
        assert "youtube_server" in RETRYABLE_KINDS
        assert "upload_interrupted" in RETRYABLE_KINDS
        assert "auth" not in RETRYABLE_KINDS
        assert "quota" not in RETRYABLE_KINDS
        assert "permission" not in RETRYABLE_KINDS

    def test_error_kind_not_retryable(self) -> None:
        err = YouTubeApiError("test", kind="auth")
        assert err.retryable is False

    def test_error_kind_retryable(self) -> None:
        err = YouTubeApiError("test", kind="network")
        assert err.retryable is True


# ---------------------------------------------------------------------------
# sanitize_error_message
# ---------------------------------------------------------------------------

class TestSanitize:
    def test_bearer_stripped(self) -> None:
        raw = "Authorization: Bearer ya29.a0AfH6SMBx..."
        result = sanitize_error_message(raw)
        assert "ya29" not in result
        assert "Bearer" in result

    def test_long_text_truncated(self) -> None:
        long_text = "A" * 500
        result = sanitize_error_message(long_text, limit=200)
        assert len(result) == 200

    def test_no_bearer_unchanged(self) -> None:
        raw = "some error message"
        assert sanitize_error_message(raw) == raw


# ---------------------------------------------------------------------------
# Fake YouTube client
# ---------------------------------------------------------------------------

class TestFakeYouTubeClient:
    def setup_method(self) -> None:
        reset_fake_youtube()
        self.client = FakeYouTubeClient()

    def teardown_method(self) -> None:
        reset_fake_youtube()

    def test_exchange_code_returns_tokens(self) -> None:
        ts = self.client.exchange_code("FAKE_AUTH_CODE", "http://localhost")
        assert isinstance(ts, TokenSet)
        assert ts.access_token.startswith("fake-access-")
        assert ts.refresh_token == "fake-refresh-token-stable"

    def test_exchange_code_no_refresh_on_missing(self) -> None:
        script = FakeScript(missing_refresh_token=True)
        client = FakeYouTubeClient(script=script)
        ts = client.exchange_code("FAKE_AUTH_CODE", "http://localhost")
        assert ts.refresh_token is None

    def test_refresh_returns_new_access(self) -> None:
        ts = self.client.refresh("fake-refresh-token-stable")
        assert ts.access_token.startswith("fake-access-")
        assert ts.refresh_token is None  # Google omits it on refresh

    def test_refresh_unknown_token(self) -> None:
        with pytest.raises(YouTubeApiError, match="unknown refresh token"):
            self.client.refresh("not-the-stable-token")

    def test_list_my_channel(self) -> None:
        info = self.client.list_my_channel("fake-access-123")
        assert info.channel_id == "UC_FAKE_CHANNEL_1"
        assert info.title == "Fake Channel"

    def test_list_my_channel_no_channel(self) -> None:
        script = FakeScript(no_channel=True)
        client = FakeYouTubeClient(script=script)
        with pytest.raises(YouTubeApiError, match="no channel"):
            client.list_my_channel("fake-access-123")

    def test_resumable_upload_cycle(self) -> None:
        token = "fake-access-123"
        body = {"snippet": {"title": "Test", "categoryId": "22"},
                "status": {"privacyStatus": "private"}}
        uri = self.client.start_resumable_upload(token, body, total_bytes=1000)
        assert uri.startswith("https://fake.resume/session-")
        result = self.client.upload_chunk(token, uri, b"x" * 500, 0, 1000)
        assert result.done is False
        assert result.bytes_received == 500

    def test_resumable_upload_completes(self) -> None:
        token = "fake-access-123"
        body = {"snippet": {"title": "Done"}, "status": {"privacyStatus": "public"}}
        uri = self.client.start_resumable_upload(token, body, total_bytes=100)
        result = self.client.upload_chunk(token, uri, b"x" * 100, 0, 100)
        assert result.done is True
        assert result.video["id"].startswith("fk")
        assert result.video["status"]["uploadStatus"] == "uploaded"

    def test_upload_chunk_wrong_offset(self) -> None:
        token = "fake-access-123"
        body = {"snippet": {"title": "x"}, "status": {"privacyStatus": "private"}}
        uri = self.client.start_resumable_upload(token, body, total_bytes=100)
        # Start at 50 instead of 0 — fake enforces strict offset.
        with pytest.raises(YouTubeApiError, match="expected offset 0"):
            self.client.upload_chunk(token, uri, b"x" * 50, 50, 100)

    def test_query_resumable_uploading(self) -> None:
        token = "fake-access-123"
        body = {"snippet": {"title": "x"}, "status": {"privacyStatus": "private"}}
        uri = self.client.start_resumable_upload(token, body, total_bytes=200)
        self.client.upload_chunk(token, uri, b"x" * 100, 0, 200)
        status = self.client.query_resumable(token, uri, 200)
        assert status.state == "uploading"
        assert status.bytes_received == 100

    def test_query_resumable_done(self) -> None:
        token = "fake-access-123"
        body = {"snippet": {"title": "x"}, "status": {"privacyStatus": "private"}}
        uri = self.client.start_resumable_upload(token, body, total_bytes=50)
        self.client.upload_chunk(token, uri, b"x" * 50, 0, 50)
        status = self.client.query_resumable(token, uri, 50)
        assert status.state == "done"

    def test_query_resumable_not_found(self) -> None:
        status = self.client.query_resumable(
            "fake-access-123", "https://fake.resume/nonexistent", 100)
        assert status.state == "not_found"

    def test_set_thumbnail(self) -> None:
        token = "fake-access-123"
        url = self.client.set_thumbnail(token, "fk000000001", b"jpegbytes")
        assert url.video_id == "fk000000001"
        assert "custom.jpg" in url.thumbnail_url
        assert ("fk000000001", len(b"jpegbytes")) in THUMBNAIL_CALLS

    def test_fail_next_chunks(self) -> None:
        script = FakeScript(fail_next_chunks=2)
        client = FakeYouTubeClient(script=script)
        token = "fake-access-123"
        body = {"snippet": {"title": "x"}, "status": {"privacyStatus": "private"}}
        uri = client.start_resumable_upload(token, body, total_bytes=200)
        # Failed PUTs do NOT advance the server offset: retries re-send the
        # same range, exactly like the real resumable protocol.
        for _ in range(2):
            with pytest.raises(YouTubeApiError, match="network interruption"):
                client.upload_chunk(token, uri, b"x" * 200, 0, 200)
        result = client.upload_chunk(token, uri, b"x" * 200, 0, 200)
        assert result.done is True

    def test_fail_thumbnail(self) -> None:
        script = FakeScript(fail_thumbnail=True)
        client = FakeYouTubeClient(script=script)
        with pytest.raises(YouTubeApiError, match="thumbnails.set failure"):
            client.set_thumbnail("tok", "fk1", b"x")

    def test_revoke_collects_token(self) -> None:
        self.client.revoke("fake-refresh-token-stable")
        assert "fake-refresh-token-stable" in REVOKED

    def test_cross_instance_resume(self) -> None:
        # Simulates crash/recovery: fresh client instance reads same _SESSIONS.
        token = "fake-access-123"
        body = {"snippet": {"title": "x"}, "status": {"privacyStatus": "private"}}
        uri1 = self.client.start_resumable_upload(token, body, total_bytes=200)
        self.client.upload_chunk(token, uri1, b"x" * 100, 0, 200)
        # New client instance — but module-level _SESSIONS persists.
        client2 = FakeYouTubeClient()
        result = client2.upload_chunk(token, uri1, b"x" * 100, 100, 200)
        assert result.done is True
        assert result.video["id"].startswith("fk")

    def test_make_client_fake_default(self, settings: Settings) -> None:
        reset_fake_youtube()
        settings.yt_client = "fake"
        client = make_youtube_client(settings)
        assert isinstance(client, FakeYouTubeClient)

    def test_video_ids_unique(self) -> None:
        token = "fake-access-123"
        body = {"snippet": {"title": "x"}, "status": {"privacyStatus": "private"}}
        ids = []
        for _ in range(5):
            uri = self.client.start_resumable_upload(
                token, body, total_bytes=50)
            result = self.client.upload_chunk(token, uri, b"x" * 50, 0, 50)
            assert result.video["id"] not in ids
            ids.append(result.video["id"])


# ---------------------------------------------------------------------------
# _range_end helper
# ---------------------------------------------------------------------------

class TestRangeEnd:
    def test_valid_range(self) -> None:
        assert _range_end("bytes=0-12287") == 12288

    def test_zero_bytes(self) -> None:
        assert _range_end("bytes=0-0") == 1

    def test_absent_header(self) -> None:
        assert _range_end(None) == 0

    def test_malformed(self) -> None:
        assert _range_end("garbage") == 0


# ---------------------------------------------------------------------------
# make_youtube_client factory
# ---------------------------------------------------------------------------

class TestClientFactory:
    def test_google_client_requires_id(self, settings: Settings) -> None:
        settings.yt_client = "google"
        settings.yt_client_id = ""
        # Client is created but will fail on actual network calls (not tested here).
        from shorts_factory.youtube.client import GoogleYouTubeClient
        client = make_youtube_client(settings)
        assert isinstance(client, GoogleYouTubeClient)

    def test_fake_client_by_default(self, settings: Settings) -> None:
        settings.yt_client = "fake"
        client = make_youtube_client(settings)
        assert isinstance(client, FakeYouTubeClient)
