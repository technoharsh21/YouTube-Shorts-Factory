"""Unified hardware auto-detection (GPU CUDA vs CPU) and VRAM concurrency guard."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

ComputeMode = Literal["auto", "gpu", "cpu"]
ResolvedDevice = Literal["cuda", "cpu"]


@dataclass(frozen=True)
class HardwareCapabilities:
    cuda_available: bool
    gpu_name: str | None
    vram_total_gb: float
    cpu_count: int


@lru_cache(maxsize=1)
def detect_hardware() -> HardwareCapabilities:
    """Probe CUDA GPU and CPU count once per process (never raises if torch absent)."""
    cuda_ok = False
    gpu_name: str | None = None
    vram_gb = 0.0
    try:
        import torch  # noqa: PLC0415

        cuda_ok = bool(torch.cuda.is_available())
        if cuda_ok:
            gpu_name = str(torch.cuda.get_device_name(0))
            props = torch.cuda.get_device_properties(0)
            vram_gb = round(float(props.total_memory) / (1024 ** 3), 2)
    except Exception:  # noqa: BLE001
        cuda_ok = False
    return HardwareCapabilities(
        cuda_available=cuda_ok,
        gpu_name=gpu_name,
        vram_total_gb=vram_gb,
        cpu_count=os.cpu_count() or 1,
    )


def resolve_device(compute_mode: str = "auto") -> ResolvedDevice:
    """Resolve ``auto | gpu | cpu`` to ``cuda`` or ``cpu``."""
    mode = (compute_mode or "auto").strip().lower()
    if mode == "cpu":
        return "cpu"
    hw = detect_hardware()
    if mode == "gpu":
        if not hw.cuda_available:
            raise RuntimeError("compute_mode='gpu' requested but no CUDA GPU is available")
        return "cuda"
    return "cuda" if hw.cuda_available else "cpu"


_GPU_SEM_LOCK = threading.Lock()
_GPU_SEMAPHORE: threading.Semaphore | None = None


def _get_gpu_semaphore() -> threading.Semaphore:
    global _GPU_SEMAPHORE
    with _GPU_SEM_LOCK:
        if _GPU_SEMAPHORE is None:
            hw = detect_hardware()
            # Allow 2 concurrent heavy GPU tasks only on >=14 GB VRAM GPUs; else 1 to prevent OOM.
            slots = 2 if hw.vram_total_gb >= 14.0 else 1
            _GPU_SEMAPHORE = threading.Semaphore(slots)
        return _GPU_SEMAPHORE


@contextmanager
def gpu_slot(device: str) -> Iterator[None]:
    """Serialize heavy GPU model execution according to available VRAM."""
    if device != "cuda":
        yield
        return
    sem = _get_gpu_semaphore()
    sem.acquire()
    try:
        yield
    finally:
        sem.release()
