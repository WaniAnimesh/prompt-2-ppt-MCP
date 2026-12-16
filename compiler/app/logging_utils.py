from __future__ import annotations

import json
import sys
import threading
import uuid
from datetime import datetime, timezone
from typing import Any


ALLOWED_LOG_FIELDS: frozenset[str] = frozenset(
    {
        "timestamp",
        "level",
        "request_id",
        "tool",
        "duration_ms",
        "outcome",
        "error_code",
        "tenant_hash",
        "event",
    }
)

_LOG_LOCK = threading.Lock()


def new_request_id() -> str:
    """Generate a unique request identifier for an MCP tool call or auth event."""
    return f"req_{uuid.uuid4().hex[:16]}"


def short_tenant_hash(tenant_key: str | None) -> str | None:
    """Return a short, non-reversible tenant hash prefix suitable for logs."""
    if not tenant_key:
        return None
    cleaned = str(tenant_key).strip()
    if not cleaned:
        return None
    return cleaned[:12]


def build_log_record(
    *,
    level: str = "INFO",
    event: str | None = None,
    request_id: str | None = None,
    tool: str | None = None,
    duration_ms: float | int | None = None,
    outcome: str | None = None,
    error_code: str | None = None,
    tenant_hash: str | None = None,
    **ignored_fields: Any,
) -> dict[str, Any]:
    """Build a structured log record enforcing the strict field allow-list.

    Any extra keyword arguments are intentionally dropped so IR text,
    usernames, tokens, or arbitrary payloads can never enter logs.
    """
    del ignored_fields
    raw: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "level": str(level).upper(),
        "event": event,
        "request_id": request_id,
        "tool": tool,
        "duration_ms": round(float(duration_ms), 2) if duration_ms is not None else None,
        "outcome": outcome,
        "error_code": error_code,
        "tenant_hash": short_tenant_hash(tenant_hash),
    }
    return {
        key: value
        for key, value in raw.items()
        if key in ALLOWED_LOG_FIELDS and value is not None
    }


def log_event(
    *,
    level: str = "INFO",
    event: str | None = None,
    request_id: str | None = None,
    tool: str | None = None,
    duration_ms: float | int | None = None,
    outcome: str | None = None,
    error_code: str | None = None,
    tenant_hash: str | None = None,
    **ignored_fields: Any,
) -> dict[str, Any]:
    """Write one JSON-lines log record strictly to sys.stderr (never stdout)."""
    record = build_log_record(
        level=level,
        event=event,
        request_id=request_id,
        tool=tool,
        duration_ms=duration_ms,
        outcome=outcome,
        error_code=error_code,
        tenant_hash=tenant_hash,
        **ignored_fields,
    )
    line = json.dumps(record, separators=(",", ":"), ensure_ascii=True)
    with _LOG_LOCK:
        sys.stderr.write(line + "\n")
        sys.stderr.flush()
    return record


__all__ = [
    "ALLOWED_LOG_FIELDS",
    "build_log_record",
    "log_event",
    "new_request_id",
    "short_tenant_hash",
]
