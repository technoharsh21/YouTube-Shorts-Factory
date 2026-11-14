"""Shared VLM provider contracts and evidence-backed data models.

The active pipeline imports these schemas and the provider factory. The retired
standalone VLM execution and scoring subsystem was removed.
"""

from .model import (
    VLM_FRAME_SCHEMA_VERSION,
    ClaimType,
    ObjectClaim,
    RelationshipClaim,
    SemanticEvidence,
    SemanticSubjects,
    SemanticTone,
    VisualSemanticEvidence,
    VLMAnalysis,
    VLMAnalysisResult,
)

__all__ = [
    "VLM_FRAME_SCHEMA_VERSION",
    "ClaimType",
    "ObjectClaim",
    "RelationshipClaim",
    "SemanticEvidence",
    "SemanticSubjects",
    "SemanticTone",
    "VLMAnalysis",
    "VLMAnalysisResult",
    "VisualSemanticEvidence",
]
