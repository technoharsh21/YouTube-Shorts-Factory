"""Encrypted at-rest storage for YouTube OAuth tokens (Phase 8, ADR-020).

Real cryptography, not invented crypto: Fernet from ``cryptography``
(AES-128-CBC + HMAC-SHA256, authenticated encryption). Base64 alone is
encoding, not encryption — the stored blob is a Fernet token.

Key priority (documented configuration, spec §4):
1. ``SSF_YT_TOKEN_KEY`` environment variable — a base64 Fernet key
   (generate: ``python -c "from cryptography.fernet import Fernet;
   print(Fernet.generate_key().decode())"``).
2. Otherwise a key auto-generated on first use at
   ``<db dir>/secrets/youtube.key``, written with mode 0600. The path sits
   under the gitignored ``storage/`` tree, so it can never be committed.

Honest limitation: when the keyfile sits next to the database, this
protects tokens against database dumps, backups, and accidental copies of
the DB file — it does NOT protect against an attacker who already controls
the same user account on this machine. That is the ceiling for a local
single-user app without a passphrase UX, and it is documented rather than
pretended away.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from cryptography.fernet import Fernet, InvalidToken

if TYPE_CHECKING:
    from ..config import Settings

KEY_FILENAME = "youtube.key"


class TokenStoreError(RuntimeError):
    """Key unavailable/invalid or blob undecryptable (e.g. key rotated)."""


class TokenKeyStore:
    """Fernet encrypt/decrypt for the connection's credential blob.

    The keystore understands tokens; repositories only ever move opaque
    strings.
    """

    def __init__(self, settings: Settings, secrets_dir: Path) -> None:
        self._settings = settings
        self._dir = Path(secrets_dir)
        self._fernet: Fernet | None = None

    @property
    def key_source(self) -> str:
        """'env' when SSF_YT_TOKEN_KEY provides the key, else 'keyfile'."""
        key = self._settings.yt_token_key
        return "env" if (key is not None and key.get_secret_value().strip()) else "keyfile"

    def _fernet_instance(self) -> Fernet:
        if self._fernet is not None:
            return self._fernet
        key = self._settings.yt_token_key
        if key is not None and key.get_secret_value().strip():
            raw = key.get_secret_value().strip().encode("utf-8")
            try:
                self._fernet = Fernet(raw)
                return self._fernet
            except (ValueError, TypeError) as exc:
                raise TokenStoreError(
                    "SSF_YT_TOKEN_KEY is not a valid Fernet key (must be a"
                    " urlsafe-base64 32-byte key)") from exc
        self._fernet = Fernet(self._load_or_create_keyfile())
        return self._fernet

    def _load_or_create_keyfile(self) -> bytes:
        path = self._dir / KEY_FILENAME
        if path.exists():
            return path.read_bytes().strip()
        self._dir.mkdir(parents=True, exist_ok=True)
        key = Fernet.generate_key()
        try:
            # Exclusive create: two workers starting at once must not both
            # generate — the loser re-reads the winner's file.
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(key)
        except FileExistsError:
            return path.read_bytes().strip()
        from ..logging_setup import get_logger
        get_logger("youtube.keystore").info(
            "generated YouTube token key",
            extra={"context": {"path": str(path), "mode": "0600"}})
        return key

    def encrypt(self, tokens: dict[str, Any]) -> str:
        """Encrypt the token payload → str for ``credential_blob``."""
        payload = json.dumps(tokens, sort_keys=True).encode("utf-8")
        return self._fernet_instance().encrypt(payload).decode("ascii")

    def decrypt(self, blob: str) -> dict[str, Any]:
        """Decrypt ``credential_blob``. Raises TokenStoreError on garbage
        (never returns partial/None data — an unreadable blob is treated
        exactly like a disconnected connection)."""
        if not blob:
            raise TokenStoreError("no stored credentials")
        try:
            payload = self._fernet_instance().decrypt(blob.encode("ascii"))
        except (InvalidToken, ValueError) as exc:
            raise TokenStoreError(
                "stored YouTube credentials cannot be decrypted"
                " (encryption key changed?) — reconnect required") from exc
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise TokenStoreError("stored credential payload is malformed")
        return data
