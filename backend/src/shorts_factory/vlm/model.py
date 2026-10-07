"""Strict Pydantic schema for VLM semantic analysis output (Phase 12).

Every structured claim carries evidence_frame_ids so claims are always
attributable to specific frames. claim_type distinguishes:
- observed  : directly visible in the frame
- inferred  : reasoned from observed evidence
- uncertain : model is not confident

The VLM must NEVER output authoritative clip timestamps.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field, field_validator

#: Schema version — bump on any structural change to invalidate caches.
VLM_FRAME_SCHEMA_VERSION = 1


class ClaimType(StrEnum):
    OBSERVED = "observed"
    INFERRED = "inferred"
    UNCERTAIN = "uncertain"


class SemanticSubjects(BaseModel):
    """Detected generic visual subjects (no real-world identity)."""

    label: str = Field(min_length=1, max_length=100)
    #: Normalized screen region as fractions [x0, y0, x1, y1] in 0..1.
    approximate_screen_region: list[float] | None = Field(
        default=None,
        description="Normalized [x0, y0, x1, y1]; None if not determinable"
    )
    confidence: float = Field(ge=0.0, le=1.0)
    claim_type: ClaimType = ClaimType.OBSERVED
    evidence_frame_ids: list[str] = Field(
        min_length=1,
        description="Frame IDs where this subject appears"
    )


class ActionClaim(BaseModel):
    """Detected action/event in the visual sequence."""

    label: str = Field(min_length=1, max_length=100)
    confidence: float = Field(ge=0.0, le=1.0)
    claim_type: ClaimType = ClaimType.OBSERVED
    evidence_frame_ids: list[str] = Field(min_length=1)


class ObjectClaim(BaseModel):
    """Detected object in the visual sequence."""

    label: str = Field(min_length=1, max_length=100)
    confidence: float = Field(ge=0.0, le=1.0)
    claim_type: ClaimType = ClaimType.OBSERVED
    evidence_frame_ids: list[str] = Field(min_length=1)


class SettingClaim(BaseModel):
    """Detected setting/environment."""

    label: str = Field(min_length=1, max_length=100)
    confidence: float = Field(ge=0.0, le=1.0)
    claim_type: ClaimType = ClaimType.OBSERVED
    evidence_frame_ids: list[str] = Field(min_length=1)


class VisualEventClaim(BaseModel):
    """Structured visual event (e.g. person enters room, person falls)."""

    label: str = Field(min_length=1, max_length=200)
    confidence: float = Field(ge=0.0, le=1.0)
    claim_type: ClaimType = ClaimType.OBSERVED
    evidence_frame_ids: list[str] = Field(min_length=1)


class RelationshipClaim(BaseModel):
    """Relationship between two detected entities."""

    subject: str = Field(min_length=1, max_length=100)
    relation: str = Field(min_length=1, max_length=100)
    object: str = Field(min_length=1, max_length=100)
    confidence: float = Field(ge=0.0, le=1.0)
    claim_type: ClaimType = ClaimType.INFERRED
    evidence_frame_ids: list[str] = Field(min_length=1)


class SemanticTone(BaseModel):
    """Overall visual tone / mood of the sequence."""

    label: str = Field(min_length=1, max_length=100)
    confidence: float = Field(ge=0.0, le=1.0)
    claim_type: ClaimType = ClaimType.INFERRED
    evidence_frame_ids: list[str] = Field(min_length=1)


class UncertaintyNote(BaseModel):
    """Explicit note about what could not be determined."""

    note: str = Field(min_length=1, max_length=500)
    #: Frames where uncertainty was noted
    evidence_frame_ids: list[str] = Field(min_length=1)


class VisualSemanticEvidence(BaseModel):
    """All structured semantic claims from VLM analysis."""

    schema_version: int = Field(default=VLM_FRAME_SCHEMA_VERSION)
    subjects: list[SemanticSubjects] = Field(default_factory=list)
    actions: list[ActionClaim] = Field(default_factory=list)
    objects: list[ObjectClaim] = Field(default_factory=list)
    setting: SettingClaim | None = None
    visual_events: list[VisualEventClaim] = Field(default_factory=list)
    relationships: list[RelationshipClaim] = Field(default_factory=list)
    tone: SemanticTone | None = None
    #: Concise plain-text summary of the visual content
    visual_summary: str = Field(default="", max_length=1000)
    #: Explicitly unknown / ambiguous observations
    uncertainties: list[UncertaintyNote] = Field(default_factory=list)

    @field_validator("visual_summary")
    @classmethod
    def _strip_summary(cls, v: str) -> str:
        return v.strip()

    def has_evidence(self) -> bool:
        """Return True if any structured evidence exists."""
        return bool(
            self.subjects
            or self.actions
            or self.objects
            or self.setting
            or self.visual_events
            or self.relationships
            or self.tone
        )

    def primary_subjects(self) -> list[str]:
        """Unique subject labels in descending confidence order."""
        seen: dict[str, float] = {}
        for s in self.subjects:
            if s.label not in seen or s.confidence > seen[s.label]:
                seen[s.label] = s.confidence
        return [label for label, _ in sorted(seen.items(), key=lambda x: -x[1])]

    def primary_events(self) -> list[str]:
        """Unique event labels in descending confidence order."""
        seen: dict[str, float] = {}
        for e in self.visual_events:
            if e.label not in seen or e.confidence > seen[e.label]:
                seen[e.label] = e.confidence
        return [label for label, _ in sorted(seen.items(), key=lambda x: -x[1])]


class SemanticEvidence(BaseModel):
    """Semantic evidence attached to a candidate (Phase 12).

    This is the authoritative shape stored on the Candidate.
    When VLM is disabled or analysis fails, all fields remain None/empty.
    """

    visual: VisualSemanticEvidence | None = None
    #: Requirement match score (0..1) if custom_instruction was provided
    requirement_match_score: float | None = Field(default=None, ge=0.0, le=1.0)
    #: Human-readable explanation of the match
    requirement_match_reason: str = ""
    #: Confidence in the match score
    requirement_match_confidence: float | None = Field(default=None, ge=0.0, le=1.0)


# ----------------------------------------------------------------------
# Raw LLM output wrappers (what the provider returns before validation)
# ----------------------------------------------------------------------


class VLMFrameRef(BaseModel):
    """A reference to a single frame used in VLM analysis."""

    frame_id: str = Field(min_length=1)
    timestamp_s: float = Field(ge=0.0)
    path: str = Field(min_length=1)
    sha256: str = Field(min_length=64, max_length=64)
    width: int = Field(ge=1)
    height: int = Field(ge=1)


class VLMAnalysisResult(BaseModel):
    """Validated VLM analysis output with full provenance."""

    result_id: str = Field(min_length=1)
    candidate_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    source_sha256: str = Field(min_length=64, max_length=64)
    provider: str
    model: str
    prompt_id: str
    prompt_version: int
    schema_version: int = Field(default=VLM_FRAME_SCHEMA_VERSION)
    frames: list[VLMFrameRef] = Field(min_length=1)
    semantic: VisualSemanticEvidence
    #: Deterministic fingerprint of the entire result
    fingerprint: str = Field(min_length=1)
    created_at: str  # ISO-8601 UTC
    processing_time_ms: int | None = None

    def to_candidate_evidence(self) -> SemanticEvidence:
        """Convert to the candidate-attached SemanticEvidence shape."""
        return SemanticEvidence(visual=self.semantic)


class VLMAnalysis(BaseModel):
    """Lightweight alias for VLMAnalysisResult when used as a domain object."""

    result_id: str = Field(min_length=1)
    candidate_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    source_sha256: str = Field(min_length=64, max_length=64)
    provider: str
    model: str
    prompt_id: str
    prompt_version: int
    schema_version: int = Field(default=VLM_FRAME_SCHEMA_VERSION)
    frames: list[VLMFrameRef] = Field(min_length=1)
    semantic: VisualSemanticEvidence
    fingerprint: str = Field(min_length=1)
    created_at: str
    processing_time_ms: int | None = None
