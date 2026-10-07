"""Phase 12: VLM semantic understanding.

This module provides optional VLM-based semantic analysis of video frames.
It is NOT a replacement for the existing deterministic vision system.

Architecture
~~~~~~~~~~~~
- ``providers.py`` — VLMProvider protocol + factory (mock/openai-compatible/gemini)
- ``schema.py``    — strict Pydantic schema for VLM output (evidence-backed claims)
- ``sampling.py`` — deterministic bounded frame sampling for VLM analysis
- ``prompts.py``  — prompt loader for the vision-semantic prompt
- ``service.py``   — VLM analysis service with caching and fingerprinting
- ``scoring.py``  — optional semantic signals for candidate scoring
- ``matching.py``  — custom instruction / requirement matching against VLM evidence
- ``select.py``    — semantic diversity integration into Phase 11 batch selection

Key principles
~~~~~~~~~~~~~~
- VLM frames are NEVER the source of truth for timestamps
- Every structured claim carries evidence_frame_ids
- claim_type distinguishes OBSERVED / INFERRED / UNCERTAIN
- VLM disabled → pipeline behaves exactly as Phase 11
- No face recognition, no biometric embeddings, no real-world identity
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
