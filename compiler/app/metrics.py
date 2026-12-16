"""In-process observability metrics for LectureForge MCP (ENH-11 Phase 2)."""
from __future__ import annotations

from collections import deque
import math
import threading
import time
from typing import Any


def _percentile(samples: list[float], pct: float) -> float | None:
    if not samples:
        return None
    ordered = sorted(samples)
    if len(ordered) == 1:
        return round(float(ordered[0]), 2)
    rank = (pct / 100.0) * (len(ordered) - 1)
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return round(float(ordered[lower]), 2)
    weight = rank - lower
    interpolated = ordered[lower] * (1.0 - weight) + ordered[upper] * weight
    return round(float(interpolated), 2)


class MetricsRegistry:
    """Thread-safe metrics collector with bounded latency/size rolling windows."""

    def __init__(self, *, max_samples: int = 1000) -> None:
        self._lock = threading.Lock()
        self._max_samples = max(10, int(max_samples))
        self._started_at = time.time()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._started_at = time.time()
            self._tool_calls_total: int = 0
            self._tool_calls_by_tool: dict[str, int] = {}
            self._errors_total: int = 0
            self._errors_by_code: dict[str, int] = {}
            self._auth_failures_total: int = 0
            self._auth_failures_by_code: dict[str, int] = {}
            self._render_latencies_ms: deque[float] = deque(maxlen=self._max_samples)
            self._deck_slide_counts: deque[int] = deque(maxlen=self._max_samples)
            self._version_counts: deque[int] = deque(maxlen=self._max_samples)
            self._download_links_issued: int = 0
            self._downloads_served: int = 0
            self._downloads_rejected: int = 0
            self._deletes_total: int = 0

    def record_tool_call(
        self,
        tool: str,
        *,
        duration_ms: float,
        outcome: str,
        error_code: str | None = None,
    ) -> None:
        with self._lock:
            self._tool_calls_total += 1
            self._tool_calls_by_tool[tool] = self._tool_calls_by_tool.get(tool, 0) + 1
            if outcome != "ok" and error_code:
                self._errors_total += 1
                self._errors_by_code[error_code] = self._errors_by_code.get(error_code, 0) + 1
            if tool == "render_presentation" and outcome == "ok":
                self._render_latencies_ms.append(float(duration_ms))

    def record_render(self, *, duration_ms: float | None = None, slide_count: int | None = None, version_count: int | None = None) -> None:
        with self._lock:
            if duration_ms is not None:
                self._render_latencies_ms.append(float(duration_ms))
            if slide_count is not None:
                self._deck_slide_counts.append(int(slide_count))
            if version_count is not None:
                self._version_counts.append(int(version_count))

    def record_auth_failure(self, error_code: str) -> None:
        with self._lock:
            self._auth_failures_total += 1
            self._auth_failures_by_code[error_code] = self._auth_failures_by_code.get(error_code, 0) + 1

    def record_download_link_issued(self) -> None:
        with self._lock:
            self._download_links_issued += 1

    def record_download_served(self) -> None:
        with self._lock:
            self._downloads_served += 1

    def record_download_rejected(self) -> None:
        with self._lock:
            self._downloads_rejected += 1

    def record_delete(self) -> None:
        with self._lock:
            self._deletes_total += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            latencies = list(self._render_latencies_ms)
            slides = [float(x) for x in self._deck_slide_counts]
            versions = list(self._version_counts)
            return {
                "uptime_seconds": round(max(0.0, time.time() - self._started_at), 2),
                "tool_calls_total": self._tool_calls_total,
                "tool_calls_by_tool": dict(sorted(self._tool_calls_by_tool.items())),
                "errors_total": self._errors_total,
                "errors_by_code": dict(sorted(self._errors_by_code.items())),
                "auth_failures_total": self._auth_failures_total,
                "auth_failures_by_code": dict(sorted(self._auth_failures_by_code.items())),
                "render_latency_ms": {
                    "count": len(latencies),
                    "p50": _percentile(latencies, 50.0),
                    "p95": _percentile(latencies, 95.0),
                    "max": round(max(latencies), 2) if latencies else None,
                },
                "deck_size_slides": {
                    "count": len(slides),
                    "p50": _percentile(slides, 50.0),
                    "p95": _percentile(slides, 95.0),
                    "max": int(max(slides)) if slides else None,
                },
                "versions_observed": {
                    "count": len(versions),
                    "max": max(versions) if versions else None,
                },
                "downloads": {
                    "links_issued": self._download_links_issued,
                    "served": self._downloads_served,
                    "rejected": self._downloads_rejected,
                },
                "deletes_total": self._deletes_total,
            }


METRICS = MetricsRegistry()


def reset_metrics() -> None:
    """Reset the global metrics registry (primarily for unit tests)."""
    METRICS.reset()


__all__ = ["METRICS", "MetricsRegistry", "reset_metrics"]
