"""Tests for hardware compute auto-detection and VRAM concurrency guard."""

from __future__ import annotations

import pytest

from shorts_factory import compute


def test_resolve_device_auto_cpu_and_gpu(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        compute,
        "detect_hardware",
        lambda: compute.HardwareCapabilities(
            cuda_available=False, gpu_name=None, vram_total_gb=0.0, cpu_count=8
        ),
    )
    assert compute.resolve_device("auto") == "cpu"
    assert compute.resolve_device("cpu") == "cpu"
    with pytest.raises(RuntimeError, match="no CUDA GPU"):
        compute.resolve_device("gpu")

    monkeypatch.setattr(
        compute,
        "detect_hardware",
        lambda: compute.HardwareCapabilities(
            cuda_available=True, gpu_name="RTX 4090", vram_total_gb=24.0, cpu_count=16
        ),
    )
    assert compute.resolve_device("auto") == "cuda"
    assert compute.resolve_device("gpu") == "cuda"
    assert compute.resolve_device("cpu") == "cpu"


def test_gpu_slot_context_manager() -> None:
    with compute.gpu_slot("cpu"):
        pass
    with compute.gpu_slot("cuda"):
        pass
