"""User authentication, password hashing, and session management."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from ..db.database import Database
from ..models import User

_SESSION_TTL = timedelta(days=30)
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{2,64}$")


class AuthError(ValueError):
    """Base authentication error."""


class UsernameExistsError(AuthError):
    """Raised when registering a username that already exists."""


class InvalidCredentialsError(AuthError):
    """Raised when login credentials are invalid."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def hash_password(password: str) -> str:
    """Hash a password with scrypt and a random 16-byte salt."""
    salt = os.urandom(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32
    )
    return f"scrypt${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against a stored scrypt hash in constant time."""
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        return False
    derived = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=len(expected)
    )
    return hmac.compare_digest(derived, expected)


def hash_token(token: str) -> str:
    """Hash a bearer session token for storage."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _row_to_user(row: Any) -> User:
    return User(
        id=row["id"],
        username=row["username"],
        display_name=row["display_name"] or row["username"],
        is_admin=bool(row["is_admin"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


class AuthService:
    """Manages user registration, login, and bearer token sessions."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def user_count(self) -> int:
        with self._db.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
        return int(row["c"]) if row else 0

    def register(
        self, username: str, password: str, display_name: str = ""
    ) -> tuple[User, str]:
        username = username.strip()
        if not _USERNAME_RE.match(username):
            raise AuthError(
                "Username must be 2-64 characters using letters, numbers, '.', '-', or '_'."
            )
        if len(password) < 4:
            raise AuthError("Password must be at least 4 characters.")
        clean_display = display_name.strip()[:80] or username

        user_id = uuid.uuid4().hex
        now_dt = _utcnow()
        now = now_dt.isoformat()
        pw_hash = hash_password(password)
        token = secrets.token_urlsafe(32)
        token_hash = hash_token(token)
        expires_at = (now_dt + _SESSION_TTL).isoformat()

        with self._db.transaction(), self._db.connect() as conn:
            existing = conn.execute(
                "SELECT id FROM users WHERE username = ? COLLATE NOCASE",
                (username,),
            ).fetchone()
            if existing is not None:
                raise UsernameExistsError("Username is already taken.")
            count_row = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
            is_first = (int(count_row["c"]) if count_row else 0) == 0
            conn.execute(
                "INSERT INTO users (id, username, display_name, password_hash,"
                " is_admin, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, username, clean_display, pw_hash, 1 if is_first else 0, now, now),
            )
            if is_first:
                # Assign any legacy unowned projects to the first registered user.
                conn.execute(
                    "UPDATE projects SET user_id = ? WHERE user_id IS NULL",
                    (user_id,),
                )
            conn.execute(
                "INSERT INTO user_sessions (token_hash, user_id, created_at, expires_at)"
                " VALUES (?, ?, ?, ?)",
                (token_hash, user_id, now, expires_at),
            )

        user = User(
            id=user_id,
            username=username,
            display_name=clean_display,
            is_admin=is_first,
            created_at=now_dt,
            updated_at=now_dt,
        )
        return user, token

    def login(self, username: str, password: str) -> tuple[User, str]:
        username = username.strip()
        if not username or not password:
            raise InvalidCredentialsError("Username and password are required.")
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE username = ? COLLATE NOCASE",
                (username,),
            ).fetchone()
            if row is None or not verify_password(password, row["password_hash"]):
                raise InvalidCredentialsError("Invalid username or password.")
            now_dt = _utcnow()
            token = secrets.token_urlsafe(32)
            conn.execute(
                "INSERT INTO user_sessions (token_hash, user_id, created_at, expires_at)"
                " VALUES (?, ?, ?, ?)",
                (
                    hash_token(token),
                    row["id"],
                    now_dt.isoformat(),
                    (now_dt + _SESSION_TTL).isoformat(),
                ),
            )
        return _row_to_user(row), token

    def get_user_by_token(self, token: str) -> User | None:
        if not token:
            return None
        now = _utcnow().isoformat()
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT u.* FROM user_sessions s"
                " JOIN users u ON u.id = s.user_id"
                " WHERE s.token_hash = ? AND s.expires_at > ?",
                (hash_token(token), now),
            ).fetchone()
        return _row_to_user(row) if row else None

    def logout(self, token: str) -> None:
        if not token:
            return
        with self._db.connect() as conn:
            conn.execute(
                "DELETE FROM user_sessions WHERE token_hash = ?",
                (hash_token(token),),
            )

    def list_users(self) -> list[User]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM users ORDER BY created_at ASC"
            ).fetchall()
        return [_row_to_user(r) for r in rows]
