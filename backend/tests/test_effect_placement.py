from shorts_factory.render.effects import place_effects


class _Provider:
    def __init__(self, response: str) -> None:
        self.response = response

    def complete(self, system: str, user: str) -> str:
        return self.response


def test_valid_ai_placement_is_used() -> None:
    result, origin = place_effects(["tx_a"], 10.0, _Provider(
        '{"placements":[{"asset_id":"tx_a","start_s":4.0}]}'
    ))
    assert origin == "ai"
    assert result == [{"asset_id": "tx_a", "start_s": 4.0}]


def test_invalid_ai_placement_uses_safe_fallback() -> None:
    result, origin = place_effects(["tx_a"], 10.0, _Provider(
        '{"placements":[{"asset_id":"other","start_s":500}]}'
    ))
    assert origin == "fallback"
    assert result == [{"asset_id": "tx_a", "start_s": 5.0}]


def test_nonfinite_and_duplicate_placements_use_fallback() -> None:
    result, origin = place_effects(["tx_a", "tx_b"], 9.0, _Provider(
        '{"placements":[{"asset_id":"tx_a","start_s":NaN}]}'
    ))
    assert origin == "fallback"
    assert result == [{"asset_id": "tx_a", "start_s": 3.0},
                      {"asset_id": "tx_b", "start_s": 6.0}]
