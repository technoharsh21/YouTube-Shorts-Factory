"""VLM providers re-export for ai/router.py.

Avoids circular imports between ai/ and vlm/ modules.
VLM providers are defined in vlm/providers.py.
"""

from __future__ import annotations

from ..vlm.providers import (
    GeminiVLMProvider,
    MockVLMProvider,
    OpenAICompatibleVLMProvider,
    VLMProvider,
    VLMProviderCapabilities,
    VLMProviderCapabilityError,
    VLMProviderError,
    make_vlm_provider,
    require_structured_json_capability,
    require_vision_capability,
)

__all__ = [
    "VLMProvider",
    "VLMProviderError",
    "VLMProviderCapabilityError",
    "VLMProviderCapabilities",
    "MockVLMProvider",
    "OpenAICompatibleVLMProvider",
    "GeminiVLMProvider",
    "make_vlm_provider",
    "require_vision_capability",
    "require_structured_json_capability",
]
