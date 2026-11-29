"""Persistent Core compilation drafts and AI-assessed moment selection."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from ..db.database import Database
from ..db.repos import CandidateRepository, CandidateRunRepository, SourceVideoRepository
from .style import CoreStyle


def _now() -> str:
    return datetime.now(UTC).isoformat()


class CoreRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def get(self, compilation_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM core_compilations WHERE id = ?", (compilation_id,)
            ).fetchone()
        if row is None:
            return None
        return {**dict(row), "source_ids": json.loads(row["source_ids_json"]),
                "run_ids": json.loads(row["run_ids_json"]),
                "moments": json.loads(row["moments_json"]),
                "style": CoreStyle.model_validate(json.loads(row["style_json"])).model_dump(),
                "steps": self.steps(row["short_id"])}

    def steps(self, short_id: str | None) -> dict[str, dict[str, Any]]:
        if not short_id:
            return {}
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT type, status, error FROM jobs "
                "WHERE json_extract(input_json, '$.short_id')=? "
                "AND type IN ('core.bgm', 'core.render', 'thumbnail', 'metadata') ORDER BY created_at, id",
                (short_id,),
            ).fetchall()
        return {row["type"]: {"status": row["status"], "error": row["error"]}
                for row in rows}

    def list_for_project(self, project_id: str) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM core_compilations WHERE project_id = ? ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        return [item for row in rows if (item := self.get(row["id"]))]

    def create(self, project_id: str, run_ids: list[str]) -> dict[str, Any]:
        runs = CandidateRunRepository(self.db)
        if not run_ids or len(run_ids) != len(set(run_ids)):
            raise ValueError("select at least one distinct candidate run")
        source_ids = []
        for run_id in run_ids:
            run = runs.get(run_id)
            if not run or run["project_id"] != project_id or run["status"] != "completed":
                raise ValueError("all candidate runs must be completed and belong to this project")
            if run["source_id"] in source_ids:
                raise ValueError("select one candidate run per source")
            source_ids.append(run["source_id"])
        compilation_id = uuid4().hex
        now = _now()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO core_compilations (id, project_id, source_ids_json, run_ids_json, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (compilation_id, project_id, json.dumps(source_ids), json.dumps(run_ids), now, now),
            )
        result = self.get(compilation_id)
        assert result is not None
        return result

    def suggestions(self, compilation: dict[str, Any]) -> list[dict[str, Any]]:
        candidates = CandidateRepository(self.db)
        sources = SourceVideoRepository(self.db)
        suggestions = []
        for run_id in compilation["run_ids"]:
            for candidate in candidates.list_for_run(run_id):
                evaluation = candidate.ai_evaluation or {}
                if candidate.status not in ("ranked", "selected") or not evaluation:
                    continue
                scores = evaluation.get("content_type_scores") or {}
                funny = float(scores.get("funny") or 0.0)
                is_ai_discovered = evaluation.get("discovery") == "gemini_audio"
                if candidate.duration_s > 10:
                    continue
                if is_ai_discovered:
                    hook = float(evaluation.get("hook_strength") or 0.0)
                    ctx = float(evaluation.get("context_completeness") or 0.0)
                    if funny < 0.70 or ctx < 0.60:
                        continue
                    score = round(0.55 * funny + 0.25 * ctx + 0.20 * hook, 4)
                    rank_hint = int(evaluation.get("discovery_rank") or 9999)
                else:
                    if funny < 0.7:
                        continue
                    score = funny
                    rank_hint = 9999
                src = sources.get(candidate.source_id)
                suggestions.append({
                    "candidate_id": candidate.candidate_id,
                    "source_id": candidate.source_id,
                    "source_name": src.filename if src else "Unknown source",
                    "start_s": candidate.start_s,
                    "end_s": candidate.end_s,
                    "duration_s": candidate.duration_s,
                    "text": candidate.text,
                    "reason": evaluation.get("reasoning", ""),
                    "score": score,
                    "_rank_hint": rank_hint,
                })
        ordered = sorted(
            suggestions,
            key=lambda c: (-c["score"], c["_rank_hint"], c["source_id"], c["start_s"]),
        )
        for item in ordered:
            item.pop("_rank_hint", None)
        return ordered

    def save(
        self, compilation_id: str, moments: list[dict[str, Any]], label: str,
        style: CoreStyle,
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE core_compilations SET moments_json=?, label=?, style_json=?, updated_at=? "
                "WHERE id=? AND status='draft'",
                (json.dumps(moments), label, style.model_dump_json(), _now(), compilation_id),
            )

    def save_style(self, compilation_id: str, style: CoreStyle) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE core_compilations SET style_json=?, updated_at=? "
                "WHERE id=? AND status IN ('draft', 'completed')",
                (style.model_dump_json(), _now(), compilation_id),
            )

    def save_ai_selections(
        self, compilation_id: str, *, style: CoreStyle | None = None, label: str | None = None,
    ) -> None:
        updates: list[str] = []
        params: list[Any] = []
        if style is not None:
            updates.append("style_json=?")
            params.append(style.model_dump_json())
        if label is not None:
            updates.append("label=?")
            params.append(label)
        if not updates:
            return
        updates.append("updated_at=?")
        params.extend([_now(), compilation_id])
        with self.db.connect() as conn:
            conn.execute(
                f"UPDATE core_compilations SET {', '.join(updates)} "
                "WHERE id=? AND status IN ('draft', 'rendering', 'completed')",
                params,
            )

    def set_state(
        self, compilation_id: str, status: str, *, short_id: str | None = None,
        error: str | None = None,
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE core_compilations SET status=?, short_id=COALESCE(?, short_id), "
                "error=?, updated_at=? WHERE id=?",
                (status, short_id, error, _now(), compilation_id),
            )
