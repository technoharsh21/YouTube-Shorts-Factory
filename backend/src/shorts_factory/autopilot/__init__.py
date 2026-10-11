"""Autopilot module for autonomous folder-to-channel Shorts production."""

from .model import (
    AUTOPILOT_SCHEMA_VERSION,
    AutopilotConfig,
    AutopilotScanResponse,
    AutopilotShortSpec,
    AutopilotState,
    EpisodeScanItem,
    ShortTypeSelection,
)
from .orchestrator import AutopilotOrchestrator
from .recipe import build_episode_short_specs, spec_to_generation_config
from .scanner import calculate_shorts_per_episode, scan_episodes_directory

__all__ = [
    "AUTOPILOT_SCHEMA_VERSION",
    "AutopilotConfig",
    "AutopilotOrchestrator",
    "AutopilotScanResponse",
    "AutopilotShortSpec",
    "AutopilotState",
    "EpisodeScanItem",
    "ShortTypeSelection",
    "build_episode_short_specs",
    "calculate_shorts_per_episode",
    "scan_episodes_directory",
    "spec_to_generation_config",
]
