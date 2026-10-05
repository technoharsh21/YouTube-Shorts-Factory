"""Structured JSON application logging.

Log records carry contextual fields (component, project_id, job_id) when
provided. Secret values must never be logged; AI keys are ``SecretStr`` in
config and redacted helpers exist for error messages.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

_CONTEXT_ATTRS = ("component", "project_id", "job_id", "worker_id")


class JsonFormatter(logging.Formatter):
    """One JSON object per line. Extras from ``record.context`` are merged."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        context: dict[str, Any] = getattr(record, "context", None) or {}
        for key in _CONTEXT_ATTRS:
            value = context.get(key, getattr(record, key, None))
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class ContextAdapter(logging.LoggerAdapter[logging.Logger]):
    """Logger adapter injecting structured context fields safely."""

    def process(self, msg: Any, kwargs: Any) -> tuple[Any, dict[str, Any]]:
        extra = dict(kwargs.get("extra") or {})
        context = dict(extra.get("context") or {})
        context.update(self.extra or {})
        extra["context"] = context
        kwargs["extra"] = extra
        return msg, kwargs


def get_logger(component: str) -> ContextAdapter:
    """Return an adapter for ``shorts_factory.<component>``."""
    logger = logging.getLogger(f"shorts_factory.{component}")
    return ContextAdapter(logger, {"component": component})


def configure_logging(level: str = "INFO", stream: Any = None) -> None:
    """Configure root logging as JSON on stdout. Idempotent."""
    handler_stream = stream if stream is not None else sys.stdout
    root = logging.getLogger()
    root.setLevel(level)
    for handler in root.handlers:
        if isinstance(handler, logging.StreamHandler) and handler.stream is handler_stream:
            handler.setFormatter(JsonFormatter())
            return
    handler = logging.StreamHandler(handler_stream)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
