"""Structured JSON logging helpers that omit sensitive or document content."""

import logging
import sys
from datetime import datetime, timezone
from typing import Any

from pythonjsonlogger.json import JsonFormatter

from app.observability.request_id import get_request_id

_CONFIGURED = False


class _SafePlatformJsonFormatter(JsonFormatter):
    """JSON log formatter enforcing standard observability fields."""

    def add_fields(
        self,
        log_record: dict[str, Any],
        record: logging.LogRecord,
        message_dict: dict[str, Any],
    ) -> None:
        super().add_fields(log_record, record, message_dict)
        log_record["timestamp"] = datetime.now(timezone.utc).isoformat()
        log_record["log_level"] = record.levelname
        log_record.setdefault("request_id", get_request_id() or None)
        log_record.setdefault("service", getattr(record, "service", "platform-gateway"))
        log_record.setdefault("operation", getattr(record, "operation", None))
        log_record.setdefault("status", getattr(record, "status", None))
        log_record.setdefault("duration_ms", getattr(record, "duration_ms", None))
        log_record.setdefault("error_code", getattr(record, "error_code", None))


def configure_logging(level: str = "INFO") -> None:
    """Configure root platform logger with structured JSON output."""
    global _CONFIGURED
    logger = logging.getLogger("finai")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    if not _CONFIGURED:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            _SafePlatformJsonFormatter("%(timestamp)s %(log_level)s %(message)s")
        )
        logger.addHandler(handler)
        logger.propagate = False
        _CONFIGURED = True


def log_event(
    level: int,
    message: str,
    *,
    service: str = "platform-gateway",
    operation: str | None = None,
    status: str | None = None,
    duration_ms: float | None = None,
    error_code: str | None = None,
    request_id: str | None = None,
    extra_metadata: dict[str, Any] | None = None,
) -> None:
    """Emit a structured log record without document contents or credentials."""
    logger = logging.getLogger("finai")
    fields: dict[str, Any] = {
        "request_id": request_id if request_id is not None else (get_request_id() or None),
        "service": service,
        "operation": operation,
        "status": status,
        "duration_ms": round(duration_ms, 2) if duration_ms is not None else None,
        "error_code": error_code,
    }
    if extra_metadata:
        forbidden_keys = {
            "content",
            "document_content",
            "raw_text",
            "query_text",
            "summary_notes",
            "password",
            "password_hash",
            "token",
            "access_token",
            "jwt",
            "secret",
        }
        for key, value in extra_metadata.items():
            if key.lower() not in forbidden_keys:
                fields[key] = value
    logger.log(level, message, extra=fields)
