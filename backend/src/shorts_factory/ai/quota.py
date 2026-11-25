"""Cross-process rolling rate limiter for AI model generation calls."""

from __future__ import annotations

import hashlib
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path


class ModelRateLimiter:
    """Reserve per-model RPM (and optional TPM/RPD) capacity in a shared SQLite ledger."""

    def __init__(
        self,
        db_path: Path,
        *,
        rpm: int = 15,
        tpm: int | None = 250_000,
        rpd: int | None = 500,
        time_fn: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if rpm < 1:
            raise ValueError("Model RPM limit must be positive")
        if tpm is not None and tpm < 1:
            raise ValueError("Model TPM limit must be positive")
        if rpd is not None and rpd < 1:
            raise ValueError("Model RPD limit must be positive")
        self.db_path = Path(db_path)
        self.rpm, self.tpm, self.rpd = rpm, tpm, rpd
        self._time, self._sleep = time_fn, sleep_fn

    def acquire(self, model: str, api_key: str, estimated_tokens: int = 1) -> None:
        """Wait until one request and its conservative token estimate fit."""
        if estimated_tokens < 1:
            raise ValueError("estimated_tokens must be positive")
        if self.tpm is not None and estimated_tokens > self.tpm:
            raise ValueError(
                f"Model request reservation {estimated_tokens} exceeds TPM limit {self.tpm}"
            )
        key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path, timeout=30, isolation_level=None) as conn:
            conn.execute("PRAGMA busy_timeout=30000")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS gemini_quota_calls ("
                "key_hash TEXT NOT NULL, model TEXT NOT NULL, at REAL NOT NULL, "
                "tokens INTEGER NOT NULL)"
            )
            while True:
                now = self._time()
                conn.execute("BEGIN IMMEDIATE")
                try:
                    conn.execute(
                        "DELETE FROM gemini_quota_calls WHERE at <= ?",
                        (now - 86_400,),
                    )
                    rows = conn.execute(
                        "SELECT at, tokens FROM gemini_quota_calls "
                        "WHERE key_hash=? AND model=? AND at > ? ORDER BY at",
                        (key_hash, model, now - 86_400),
                    ).fetchall()
                    minute_rows = [(at, tokens) for at, tokens in rows if at > now - 60]
                    day_full = self.rpd is not None and len(rows) >= self.rpd
                    minute_full = len(minute_rows) >= self.rpm
                    tokens_full = (
                        self.tpm is not None
                        and sum(tokens for _, tokens in minute_rows) + estimated_tokens > self.tpm
                    )
                    if not day_full and not minute_full and not tokens_full:
                        conn.execute(
                            "INSERT INTO gemini_quota_calls(key_hash, model, at, tokens) "
                            "VALUES (?, ?, ?, ?)",
                            (key_hash, model, now, estimated_tokens),
                        )
                        conn.execute("COMMIT")
                        return

                    expiries: list[float] = []
                    if day_full:
                        expiries.append(rows[0][0] + 86_400)
                    if minute_full or tokens_full:
                        expiries.append(min(at for at, _ in minute_rows) + 60)
                    delay = max(0.01, min(expiries) - now)
                    conn.execute("ROLLBACK")
                except BaseException:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
                self._sleep(delay)


# Backwards-compatible alias for existing imports and tests.
GeminiQuotaLimiter = ModelRateLimiter
