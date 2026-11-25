"""Runtime Settings API routes.

Routes:
  GET  /settings        — effective non-secret settings, masked secret status, model catalogs
  PUT  /settings        — validate & persist settings/secret overrides to SQLite
  POST /settings/reset  — clear DB overrides (all or selected keys) back to .env/defaults
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, ValidationError

from ..config import Settings
from ..db.database import Database
from ..settings_store import (
    BOOTSTRAP_FIELDS,
    MANAGEABLE_FIELDS,
    SECRET_FIELDS,
    _repo_for,
    apply_db_overrides,
    build_settings_payload,
)

_settings_router = APIRouter(prefix="/settings", tags=["settings"])

_db: Database | None = None
_settings: Settings | None = None


def init_settings_routes(db: Database, settings: Settings) -> None:
    global _db, _settings
    _db = db
    _settings = settings


def _require_state() -> tuple[Database, Settings]:
    if _db is None or _settings is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "settings service not ready",
        )
    return _db, _settings


class UpdateSettingsRequest(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, str | None] = Field(default_factory=dict)


class ResetSettingsRequest(BaseModel):
    keys: list[str] | None = None


@_settings_router.get("")
def get_runtime_settings() -> dict[str, Any]:
    """Return effective settings, masked secret status, and supported model catalogs."""
    db, settings = _require_state()
    apply_db_overrides(settings, db)
    return build_settings_payload(settings, db)


@_settings_router.put("")
def update_runtime_settings(body: UpdateSettingsRequest) -> dict[str, Any]:
    """Validate and save runtime settings and encrypted API keys."""
    db, settings = _require_state()

    unknown_values = set(body.values) - MANAGEABLE_FIELDS
    unknown_secrets = set(body.secrets) - SECRET_FIELDS
    blocked = (set(body.values) | set(body.secrets)) & BOOTSTRAP_FIELDS
    if blocked:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Bootstrap settings must be configured via environment: {sorted(blocked)}",
        )
    if unknown_values:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Unknown or non-editable setting(s): {sorted(unknown_values)}",
        )
    if unknown_secrets:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Unknown secret field(s): {sorted(unknown_secrets)}",
        )

    repo = _repo_for(settings, db)
    #Snapshot current overrides so we can roll back if Pydantic validation fails.
    previous = repo.get_all_overrides()

    updates: dict[str, Any] = {}
    for k, v in body.values.items():
        if k in SECRET_FIELDS:
            continue
        updates[k] = v
    secret_keys: set[str] = set()
    for k, v in body.secrets.items():
        updates[k] = v
        secret_keys.add(k)

    try:
        repo.set_overrides(updates, secret_keys=secret_keys)
        apply_db_overrides(settings, db)
    except ValidationError as exc:
        # Restore previous overrides cleanly
        repo.delete_overrides()
        if previous:
            restore_vals = {k: v for k, (v, _) in previous.items()}
            restore_secs = {k for k, (_, is_sec) in previous.items() if is_sec}
            repo.set_overrides(restore_vals, secret_keys=restore_secs)
        apply_db_overrides(settings, db)
        msgs = [
            f"{'.'.join(str(p) for p in err.get('loc', ()))}: {err.get('msg', 'invalid value')}"
            for err in exc.errors()
        ]
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="; ".join(msgs) or "Invalid settings",
        ) from exc

    return build_settings_payload(settings, db)


@_settings_router.post("/reset")
def reset_runtime_settings(body: ResetSettingsRequest) -> dict[str, Any]:
    """Clear DB overrides back to .env / built-in defaults."""
    db, settings = _require_state()
    repo = _repo_for(settings, db)
    repo.delete_overrides(body.keys)
    apply_db_overrides(settings, db)
    return build_settings_payload(settings, db)
