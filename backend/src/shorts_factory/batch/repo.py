"""Phase 11: batch repository — persistence for batches and batch_items."""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from ..db.database import Database
from .model import (
    BATCH_ITEM_STATUSES,
    BATCH_STATUS_TRANSITIONS,
    VALID_BATCH_STATUSES,
    BatchItemSelection,
    BatchProgress,
    compute_batch_progress,
)


def _utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


def _new_id() -> str:
    return uuid.uuid4().hex


def _row_to_batch(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "source_id": row["source_id"],
        "run_id": row["run_id"],
        "requested_count": row["requested_count"],
        "requirements_json": json.loads(row["requirements_json"]),
        "requirements_fingerprint": row["requirements_fingerprint"],
        "selection_config_json": json.loads(row["selection_config_json"]),
        "status": row["status"],
        "error": row["error"],
        "provenance_json": json.loads(row["provenance_json"]) if row["provenance_json"] else {},
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "completed_at": row["completed_at"],
    }


class BatchRepository:
    """Persistence for short batches."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def create(
        self,
        *,
        project_id: str,
        source_id: str,
        run_id: str,
        requested_count: int,
        requirements: dict[str, Any],
        requirements_fingerprint: str,
        selection_config: dict[str, Any],
        fingerprint: str | None = None,
    ) -> dict[str, Any]:
        batch_id = _new_id()
        now = _utcnow_iso()
        fp = fingerprint or _new_id()
        provenance: dict[str, Any] = {
            "selection_algorithm": "diversity_greedy_v1",
            "selection_config": selection_config,
        }
        with self._db.connect() as conn:
            conn.execute(
                "INSERT INTO short_batch (id, project_id, source_id, run_id,"
                " requested_count, requirements_json, requirements_fingerprint,"
                " selection_config_json, status, provenance_json,"
                " fingerprint, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'created', ?, ?, ?, ?)",
                (batch_id, project_id, source_id, run_id, requested_count,
                 json.dumps(requirements), requirements_fingerprint,
                 json.dumps(selection_config), json.dumps(provenance),
                 fp, now, now),
            )
        batch = self.get(batch_id)
        assert batch is not None
        return batch

    def get(self, batch_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM short_batch WHERE id = ?", (batch_id,)
            ).fetchone()
        return _row_to_batch(row) if row else None

    def get_by_fingerprint(self, fingerprint: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM short_batch WHERE fingerprint = ?", (fingerprint,)
            ).fetchone()
        return _row_to_batch(row) if row else None

    def list_for_project(self, project_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM short_batch WHERE project_id = ?"
                " ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        return [_row_to_batch(r) for r in rows]

    def list_for_source(self, source_id: str) -> list[dict[str, Any]]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM short_batch WHERE source_id = ?"
                " ORDER BY created_at DESC",
                (source_id,),
            ).fetchall()
        return [_row_to_batch(r) for r in rows]

    def set_status(
        self,
        batch_id: str,
        status: str,
        error: str | None = None,
    ) -> dict[str, Any]:
        batch = self.get(batch_id)
        if batch is None:
            raise KeyError(f"batch {batch_id} not found")
        current = batch["status"]
        if status not in VALID_BATCH_STATUSES:
            raise ValueError(f"invalid batch status: {status!r}")
        allowed = BATCH_STATUS_TRANSITIONS.get(current, set())
        if status not in allowed and current != status:
            raise ValueError(
                f"invalid batch transition {current!r} -> {status!r}"
            )
        now = _utcnow_iso()
        completed_at = now if status in {"completed", "failed", "cancelled", "partial"} else None
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE short_batch SET status = ?, error = ?, updated_at = ?,"
                " completed_at = COALESCE(?, completed_at)"
                " WHERE id = ?",
                (status, error, now, completed_at, batch_id),
            )
        updated = self.get(batch_id)
        assert updated is not None
        return updated

    def set_provenance(
        self,
        batch_id: str,
        provenance: dict[str, Any],
    ) -> None:
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE short_batch SET provenance_json = ?, updated_at = ?"
                " WHERE id = ?",
                (json.dumps(provenance), now, batch_id),
            )

    def set_completed(self, batch_id: str) -> dict[str, Any]:
        """Set completed or partial based on item states."""
        items = BatchItemRepository(self._db).list_for_batch(batch_id)
        progress = compute_batch_progress(items)
        if progress.failed > 0 and progress.completed > 0:
            return self.set_status(batch_id, "partial")
        elif progress.completed == progress.requested and progress.failed == 0:
            return self.set_status(batch_id, "completed")
        elif progress.failed > 0:
            return self.set_status(batch_id, "partial")
        result = self.get(batch_id)
        assert result is not None
        return result


class BatchItemRepository:
    """Persistence for batch items (one row per candidate in a batch)."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def create_many(
        self,
        batch_id: str,
        selections: list[BatchItemSelection],
        short_ids: list[str] | None = None,
    ) -> int:
        if not selections:
            return 0
        now = _utcnow_iso()
        rows: list[tuple[Any, ...]] = []
        for idx, sel in enumerate(selections):
            short_id = short_ids[idx] if short_ids and idx < len(short_ids) else None
            rows.append((
                _new_id(),
                batch_id,
                sel.candidate_id,
                short_id,
                "pending",
                sel.base_score,
                sel.diversity_bonus,
                sel.overlap_penalty,
                sel.scene_penalty,
                sel.selection_score,
                sel.selection_reason,
                sel.rejection_reason,
                json.dumps(sel.scene_ids),
                sel.start_s,
                sel.end_s,
                sel.duration_s,
                sel.content_type_score,
                json.dumps(asdict(sel)),
                now,
                now,
            ))
        placeholders = ", ".join("?" * 20)
        with self._db.connect() as conn:
            conn.executemany(
                f"INSERT INTO short_batch_item (id, batch_id, candidate_id,"
                f" short_id, status, base_score, diversity_bonus,"
                f" overlap_penalty, scene_penalty, selection_score,"
                f" selection_reason, rejection_reason, scene_ids_json,"
                f" start_s, end_s, duration_s, content_type_score,"
                f" selection_meta_json, created_at, updated_at)"
                f" VALUES ({placeholders})",
                rows,
            )
        return len(rows)

    def get(self, item_id: str) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM short_batch_item WHERE id = ?", (item_id,)
            ).fetchone()
        return _row_to_batch_item(row) if row else None

    def list_for_batch(
        self,
        batch_id: str,
        statuses: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM short_batch_item WHERE batch_id = ?"
        params: list[Any] = [batch_id]
        if statuses:
            query += " AND status IN (" + ", ".join("?" * len(statuses)) + ")"
            params.extend(statuses)
        query += " ORDER BY selection_score DESC, start_s ASC, id"
        with self._db.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [_row_to_batch_item(r) for r in rows]

    def get_by_candidate(
        self, batch_id: str, candidate_id: str
    ) -> dict[str, Any] | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM short_batch_item WHERE batch_id = ? AND candidate_id = ?"
                " ORDER BY id LIMIT 1",
                (batch_id, candidate_id),
            ).fetchone()
        return _row_to_batch_item(row) if row else None

    def bind_short(
        self,
        batch_id: str,
        candidate_id: str,
        short_id: str,
    ) -> None:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE short_batch_item SET short_id = ?,"
                " updated_at = ?"
                " WHERE batch_id = ? AND candidate_id = ?",
                (short_id, _utcnow_iso(), batch_id, candidate_id),
            )

    def set_status(
        self,
        item_id: str,
        status: str,
        error: str | None = None,
    ) -> dict[str, Any]:
        if status not in BATCH_ITEM_STATUSES:
            raise ValueError(f"invalid batch item status: {status!r}")
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE short_batch_item SET status = ?, error = ?, updated_at = ?"
                " WHERE id = ?",
                (status, error, now, item_id),
            )
        updated = self.get(item_id)
        assert updated is not None
        return updated

    def set_status_by_short_id(
        self,
        short_id: str,
        status: str,
        error: str | None = None,
    ) -> dict[str, Any] | None:
        if status not in BATCH_ITEM_STATUSES:
            raise ValueError(f"invalid batch item status: {status!r}")
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE short_batch_item SET status = ?, error = ?, updated_at = ?"
                " WHERE short_id = ?",
                (status, error, now, short_id),
            )
            # Find the updated row inside the same connection — reading it
            # after the context manager exits would use a closed connection.
            row = conn.execute(
                "SELECT id FROM short_batch_item WHERE short_id = ?",
                (short_id,),
            ).fetchone()
        if row is None:
            return None
        return self.get(row["id"])

    def set_short_id_null(self, batch_id: str, candidate_id: str) -> None:
        """Clear short_id when a short is cancelled/failed before render."""
        now = _utcnow_iso()
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE short_batch_item SET short_id = NULL, updated_at = ?"
                " WHERE batch_id = ? AND candidate_id = ?",
                (now, batch_id, candidate_id),
            )

    def get_progress(self, batch_id: str) -> BatchProgress:
        items = self.list_for_batch(batch_id)
        return compute_batch_progress(items)


def _row_to_batch_item(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "batch_id": row["batch_id"],
        "candidate_id": row["candidate_id"],
        "short_id": row["short_id"],
        "status": row["status"],
        "error": row["error"],
        "base_score": row["base_score"],
        "diversity_bonus": row["diversity_bonus"],
        "overlap_penalty": row["overlap_penalty"],
        "scene_penalty": row["scene_penalty"],
        "selection_score": row["selection_score"],
        "selection_reason": row["selection_reason"],
        "rejection_reason": row["rejection_reason"],
        "scene_ids": json.loads(row["scene_ids_json"]) if row["scene_ids_json"] else [],
        "start_s": row["start_s"],
        "end_s": row["end_s"],
        "duration_s": row["duration_s"],
        "content_type_score": row["content_type_score"],
        "selection_meta": (
            json.loads(row["selection_meta_json"])
            if row["selection_meta_json"]
            else {}
        ),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
