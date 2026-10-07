# Phase 11: Batch Optimization / Multi-Short Generation

**Status: Complete**

"Analyze once, generate many." A batch coordinates generating N Shorts from one source using existing candidates, with diversity-aware selection, durable progress tracking, and partial success support.

## What was built

### Core module (`backend/src/shorts_factory/batch/`)

| File | Purpose |
|------|---------|
| `model.py` | Domain model: `BatchItemSelection`, `BatchSelectionConfig`, `BatchRequirements`, `BatchProgress`, `BatchSelectionResult`. Status literals, transition map, progress computation. |
| `select.py` | Diversity-aware greedy selection algorithm. Temporal IoU overlap detection, scene-reuse soft penalties, content-type diversity bonuses. Deterministic (stable sort). |
| `repo.py` | Persistence: `BatchRepository` and `BatchItemRepository`. Full CRUD for `short_batch` and `short_batch_item` rows. |
| `pipeline.py` | `BatchRunner` handling `batch.select` and `batch.short` job types. Handlers: `handle_batch_select` (diversity selection + short creation + enqueue), `handle_batch_short` (sync short→batch item status). |
| `__init__.py` | Module exports. |

### Database schema v9 (`backend/src/shorts_factory/db/database.py`)

```sql
CREATE TABLE short_batch (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    fingerprint TEXT UNIQUE NOT NULL,  -- idempotency key
    requested_count INTEGER NOT NULL,
    requirements_json TEXT NOT NULL,
    requirements_fingerprint TEXT NOT NULL,
    selection_config_json TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    provenance_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE short_batch_item (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES short_batch(id),
    candidate_id TEXT NOT NULL,
    short_id TEXT,
    status TEXT NOT NULL,
    error TEXT,
    base_score REAL,
    diversity_bonus REAL DEFAULT 0,
    overlap_penalty REAL DEFAULT 0,
    scene_penalty REAL DEFAULT 0,
    selection_score REAL,
    selection_reason TEXT DEFAULT '',
    rejection_reason TEXT DEFAULT '',
    scene_ids_json TEXT,
    start_s REAL DEFAULT 0,
    end_s REAL DEFAULT 0,
    duration_s REAL DEFAULT 0,
    content_type_score REAL,
    selection_meta_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
```

### API routes (`backend/src/shorts_factory/api/batch_routes.py`)

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/batches/` | Create a batch (validates source + run exist, fingerprint for idempotency) |
| `GET` | `/project/{project_id}/batches` | List batches for a project |
| `GET` | `/batches/{batch_id}` | Get batch with progress |
| `GET` | `/batches/{batch_id}/items` | List batch items (selected + rejected) |
| `GET` | `/batches/{batch_id}/shorts` | Get short records for batch items |
| `POST` | `/batches/{batch_id}/cancel` | Cancel batch and all non-terminal items |
| `POST` | `/batches/{batch_id}/retry-failed` | Retry failed items only |
| `GET` | `/batches/{batch_id}/provenance` | Get selection provenance |

### Integration points

- **Worker** (`backend/src/shorts_factory/worker/main.py`): `BatchRunner` injected into `CompositeRunner`. `batch.select` and `batch.short` jobs dispatched to it.
- **API lifespan** (`backend/src/shorts_factory/api/main.py`): `init_batch_service(db, queue, settings)` called on startup.
- **Router** (`backend/src/shorts_factory/api/routes.py`): Batch routes included under `/batches`.

## Key design decisions

1. **Not a separate queue** — batch shorts are normal `SHORT_JOB_TYPES` on the existing queue. Cancellation and progress are uniform.
2. **Diversity-aware greedy** — NOT "pick top N by score." Sort by (score desc, start_s asc, candidate_id asc), then greedily pick non-overlapping candidates with diversity bonuses and scene penalties.
3. **Deterministic selection** — stable sort ensures same inputs → identical output.
4. **Partial success** — batch completes as `partial` when some shorts fail. Retry-failed only replans failed items.
5. **Idempotency** — fingerprint on `short_batch` row prevents duplicate batch creation.
6. **Progress derived from DB** — `compute_batch_progress()` counts batch_items by status. Survives process restart.

## Batch lifecycle

```
created → selecting → generating → rendering → reviewing → completed
           ↓             ↓            ↓
         failed        failed       failed
           ↓             ↓            ↓
       cancelled      cancelled     cancelled
                                          ↓
                                    partial
```

## Verification

- All 705 tests pass (705 passed, 2 skipped, 4 warnings)
- mypy strict: 0 errors across 108 files
- ruff: 0 errors in batch module
- Schema version bumped to 9, all migration tests updated

## Files changed

```
backend/src/shorts_factory/batch/__init__.py      [new]
backend/src/shorts_factory/batch/model.py         [new]
backend/src/shorts_factory/batch/select.py       [new]
backend/src/shorts_factory/batch/repo.py          [new]
backend/src/shorts_factory/batch/pipeline.py      [new]
backend/src/shorts_factory/api/batch_routes.py   [new]
backend/src/shorts_factory/api/schemas.py         [modified]
backend/src/shorts_factory/api/main.py            [modified]
backend/src/shorts_factory/api/routes.py         [modified]
backend/src/shorts_factory/db/database.py         [modified]
backend/src/shorts_factory/worker/main.py         [modified]
backend/tests/test_phase5_db_v5.py               [modified]
backend/tests/test_phase9_db_v7.py               [modified]
```
