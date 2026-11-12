from shorts_factory.ai.evaluation import ground_type_evidence


def test_only_supplied_transcript_or_visual_evidence_is_retained() -> None:
    result = ground_type_evidence(
        {"type_evidence": {"funny": "What a joke", "action": "runs away",
                           "surprise": "invented event", "unknown": "What a joke"}},
        "He says: What a joke!", "A character runs away rapidly.",
    )
    assert result["type_evidence"] == {"funny": "What a joke", "action": "runs away"}
    assert result["type_evidence_source"] == {"funny": "transcript", "action": "visual_summary"}
