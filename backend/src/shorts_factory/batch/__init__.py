"""Phase 11: batch optimization — multi-Short generation from one source.

"Analyze once, generate many."

The batch module provides:
- Domain model (batch, batch items, selection config)
- Diversity-aware candidate selection algorithm
- Persistence via BatchRepository / BatchItemRepository
- BatchRunner for batch.* job types
- Coordination with the existing JobQueue (shorts are independent jobs)
- API routes and UI components

Key design:
- The batch is a COORDINATOR, not a separate queue.
- Individual shorts are normal SHORT_JOB_TYPES on the existing queue.
- Progress is derived from batch_items rows (survives process restart).
- Partial success is honest: some shorts may complete while others fail.
- Selection is deterministic and explainable.
"""

from .model import (
    BATCH_ITEM_STATUSES,
    BATCH_STATUS_TRANSITIONS,
    VALID_BATCH_STATUSES,
    BatchItemSelection,
    BatchProgress,
    BatchProvenance,
    BatchRequirements,
    BatchSelectionConfig,
    compute_batch_progress,
)
from .pack import build_production_pack
from .pipeline import (
    BATCH_JOB_TYPES,
    BatchDeps,
    BatchRunner,
    enqueue_batch_select,
    enqueue_batch_short_sync,
)
from .repo import BatchItemRepository, BatchRepository
from .select import select_diverse_candidates

__all__ = [
    "BATCH_JOB_TYPES",
    "BATCH_STATUS_TRANSITIONS",
    "BATCH_ITEM_STATUSES",
    "VALID_BATCH_STATUSES",
    "BatchItemSelection",
    "BatchProgress",
    "BatchProvenance",
    "BatchRequirements",
    "BatchSelectionConfig",
    "BatchRunner",
    "BatchDeps",
    "BatchRepository",
    "BatchItemRepository",
    "build_production_pack",
    "select_diverse_candidates",
    "compute_batch_progress",
    "enqueue_batch_select",
    "enqueue_batch_short_sync",
]
