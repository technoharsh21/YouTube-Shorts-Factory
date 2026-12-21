"""Explicit provider CONNECTIVITY health checks.

Why this exists: the per-process health tracker in :mod:`.router` only
knows about AI calls made *in the current process*. AI jobs run in the
worker, so the API process's tracker is legitimately empty and can say
nothing about whether the configured gateway is reachable. Configuration
existence is also NOT proof of reachability — only an actual request is.

So: a real, lightweight completion request through the SAME provider
factory and SAME auth configuration the pipeline uses, bounded by a
dashboard-friendly timeout, with the outcome persisted in ``ai_health_check``
(shared across processes via SQLite). No stored row ever means ``unknown``.

Never store or echo API keys: only :class:`ProviderError` messages
(which are sanitized by the provider layer) become the stored summary.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from ..config import Settings
from ..db.database import Database
from ..db.repos import AiHealthCheckRepository
from ..logging_setup import get_logger
from .providers import ProviderError, make_provider

log = get_logger("ai.healthcheck")

#: Whole-check budget. The provider HTTP timeout is larger (120 s); a
#: gateway that has not answered within this budget is unhealthy from the
#: dashboard's point of view. The abandoned request thread is a daemon and
#: dies on its own socket timeout.
HEALTH_CHECK_TIMEOUT_S = 20.0

_PING_SYSTEM = "You are a connectivity probe. Reply with exactly {\"ok\": true}."
_PING_USER = "Reply with the JSON object {\"ok\": true} and nothing else."


@dataclass(frozen=True)
class HealthCheckOutcome:
    """What one check concluded. ``status``: healthy | unhealthy."""

    provider: str
    status: str
    latency_ms: int | None
    error: str | None


class HealthCheckBusyError(RuntimeError):
    """A check for this provider is already in flight (no duplicates)."""


class ProviderNotConfiguredError(RuntimeError):
    """No provider under this name to check (never pretend otherwise)."""


# Per-process in-flight guard. The dashboard talks only to the API process,
# so this (plus the endpoint's 409) is the duplicate-check prevention.
_inflight: set[str] = set()
_inflight_lock = threading.Lock()


def llm_provider_name(settings: Settings) -> str:
    """The configured LLM provider name ('' when none)."""
    p = (settings.ai_provider or "").strip().lower()
    return "" if p == "none" else p


def vlm_provider_name(settings: Settings) -> str:
    """The configured VLM provider key (``vlm-<provider>`` or '' when disabled)."""
    if not settings.vlm_enabled:
        return ""
    p = (settings.vlm_provider or "").strip().lower()
    if not p or p == "none":
        return ""
    return f"vlm-{p}"


def run_provider_health_check(settings: Settings, db: Database,
                              provider: str) -> HealthCheckOutcome:
    """Execute one real connectivity check and persist its result.

    Raises :class:`ProviderNotConfiguredError` (nothing configured under
    this name) and :class:`HealthCheckBusyError` (check already running).
    """
    name = (provider or "").strip().lower()
    configured_llm = llm_provider_name(settings)
    configured_vlm = vlm_provider_name(settings)
    is_llm = bool(configured_llm and name == configured_llm)
    is_vlm = bool(configured_vlm and name == configured_vlm)
    if not is_llm and not is_vlm:
        raise ProviderNotConfiguredError(
            f"provider {provider!r} is not the configured AI provider")

    with _inflight_lock:
        if name in _inflight:
            raise HealthCheckBusyError(
                f"a health check for {name!r} is already running")
        _inflight.add(name)
    try:
        outcome = _probe(settings, name, is_vlm=is_vlm)
        AiHealthCheckRepository(db).record(
            provider=name, status=outcome.status,
            latency_ms=outcome.latency_ms, error=outcome.error)
        log.info("ai health check", extra={"context": {
            "provider": name, "status": outcome.status,
            "latency_ms": outcome.latency_ms}})
        return outcome
    finally:
        with _inflight_lock:
            _inflight.discard(name)


def _probe(settings: Settings, provider: str, *, is_vlm: bool = False) -> HealthCheckOutcome:
    try:
        if is_vlm:
            vlm_secret = (
                settings.vlm_api_key
                or settings.ai_gemini_api_key
                or settings.ai_api_key
            )
            impl = make_provider(
                settings.vlm_provider,
                model=settings.vlm_model,
                base_url=settings.vlm_base_url,
                api_key=(vlm_secret.get_secret_value() if vlm_secret else None),
            )
        else:
            impl = make_provider(
                provider,
                model=settings.ai_model,
                base_url=settings.ai_base_url,
                api_key=(settings.ai_api_key.get_secret_value()
                         if settings.ai_api_key else None),
            )
    except ProviderError as exc:
        # e.g. openai-compatible without base_url/model -> cannot reach
        return HealthCheckOutcome(provider, "unhealthy", None,
                                  _summarize(str(exc)))
    if impl is None:  # pragma: no cover — guarded by caller
        return HealthCheckOutcome(provider, "unhealthy", None,
                                  "provider is disabled")

    box: dict[str, object] = {}

    def call() -> None:
        t0 = time.monotonic()
        try:
            impl.complete(_PING_SYSTEM, _PING_USER)
            box["ms"] = int((time.monotonic() - t0) * 1000)
        except Exception as exc:  # noqa: BLE001 — classified below
            box["error"] = exc

    thread = threading.Thread(target=call, daemon=True,
                              name=f"ai-healthcheck-{provider}")
    thread.start()
    thread.join(HEALTH_CHECK_TIMEOUT_S)

    if thread.is_alive():
        return HealthCheckOutcome(
            provider, "unhealthy",
            int(HEALTH_CHECK_TIMEOUT_S * 1000),
            f"health check timed out after "
            f"{HEALTH_CHECK_TIMEOUT_S:.0f}s — gateway did not respond")
    err = box.get("error")
    if err is not None:
        msg = str(err) if isinstance(err, ProviderError) else \
            f"unexpected error: {type(err).__name__}"
        return HealthCheckOutcome(provider, "unhealthy", None, _summarize(msg))
    ms = box.get("ms")
    return HealthCheckOutcome(provider, "healthy",
                              ms if isinstance(ms, int) else None, None)


def _summarize(message: str) -> str:
    """Concise, credential-free failure summary.

    ``ProviderError`` messages are sanitized by the provider layer (never
    contain headers/keys); we only bound the length. An explicit key-name
    guard makes the credential-free contract self-evident here too.
    """
    summary = " ".join(message.split())[:180]
    for marker in ("Bearer ", "Authorization", "api_key", "sk-"):
        if marker.lower() in summary.lower():  # belt-and-braces, never store
            return "provider reported an error (details suppressed)"
    return summary


def health_rows(db: Database, settings: Settings) -> list[dict[str, object]]:
    """Configured providers + their LAST check result (or unknown).

    Configuration and connectivity stay separate facts: a configured
    provider with no check on record is ``unknown`` — never shown as
    working, never shown as missing. Shared view for /ai/health and
    /dashboard (fresh DB read, so every process agrees).
    """
    provider = llm_provider_name(settings)
    rows: list[dict[str, object]] = []
    if provider:
        last = AiHealthCheckRepository(db).latest(provider)
        rows.append({
            "provider": provider,
            "model": settings.ai_model or None,
            "health": str(last["status"]) if last else "unknown",
            "error": last.get("error") if last else None,
            "checked_at": last.get("checked_at") if last else None,
            "latency_ms": last.get("latency_ms") if last else None,
        })
    vlm_key = vlm_provider_name(settings)
    if vlm_key:
        last_vlm = AiHealthCheckRepository(db).latest(vlm_key)
        rows.append({
            "provider": vlm_key,
            "model": settings.vlm_model or None,
            "health": str(last_vlm["status"]) if last_vlm else "unknown",
            "error": last_vlm.get("error") if last_vlm else None,
            "checked_at": last_vlm.get("checked_at") if last_vlm else None,
            "latency_ms": last_vlm.get("latency_ms") if last_vlm else None,
        })
    return rows
