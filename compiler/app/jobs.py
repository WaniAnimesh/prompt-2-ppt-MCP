"""Bounded asynchronous job manager with per-user fair concurrency (ENH-08 Phase 3)."""
from __future__ import annotations

from collections import OrderedDict
import concurrent.futures
from datetime import datetime, timezone
import os
import threading
from typing import Any, Callable
import uuid


DEFAULT_JOB_WORKERS: int = 4
DEFAULT_MAX_CONCURRENT_JOBS_PER_USER: int = 2
DEFAULT_MAX_JOB_HISTORY: int = 500


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


class JobBusyError(RuntimeError):
    """Raised when a user exceeds their per-user concurrent job quota."""

    def __init__(self, message: str, *, retry_after_seconds: int = 2) -> None:
        self.retry_after_seconds = retry_after_seconds
        super().__init__(message)


class JobManager:
    """Thread-pool job runner with per-user fair concurrency limits and bounded history."""

    def __init__(
        self,
        *,
        max_workers: int | None = None,
        max_concurrent_per_user: int | None = None,
        max_history: int = DEFAULT_MAX_JOB_HISTORY,
    ) -> None:
        self._max_workers = max_workers or _env_int("LECTUREFORGE_JOB_WORKERS", DEFAULT_JOB_WORKERS)
        self._max_per_user = max_concurrent_per_user or _env_int(
            "LECTUREFORGE_MAX_CONCURRENT_JOBS_PER_USER", DEFAULT_MAX_CONCURRENT_JOBS_PER_USER
        )
        self._max_history = max(10, int(max_history))
        self._lock = threading.Lock()
        self._jobs: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._active_per_user: dict[str, int] = {}
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=self._max_workers,
            thread_name_prefix="lf-job",
        )

    def submit_job(
        self,
        job_type: str,
        user_key: str,
        fn: Callable[[], dict[str, Any]],
        *,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Submit a background job, enforcing per-user concurrency fairness."""
        job_id = f"job_{uuid.uuid4().hex[:16]}"
        created_at = _utc_now()
        with self._lock:
            active = self._active_per_user.get(user_key, 0)
            if active >= self._max_per_user:
                raise JobBusyError(
                    f"Concurrent job limit ({self._max_per_user}) reached for this user.",
                    retry_after_seconds=2,
                )
            self._active_per_user[user_key] = active + 1
            record: dict[str, Any] = {
                "job_id": job_id,
                "job_type": job_type,
                "user_key": user_key,
                "request_id": request_id,
                "status": "queued",
                "created_at": created_at,
                "started_at": None,
                "completed_at": None,
                "result": None,
                "error": None,
            }
            self._jobs[job_id] = record
            while len(self._jobs) > self._max_history:
                self._jobs.popitem(last=False)

        def _runner() -> None:
            with self._lock:
                record["status"] = "running"
                record["started_at"] = _utc_now()
            try:
                result = fn()
                with self._lock:
                    record["status"] = "completed"
                    record["completed_at"] = _utc_now()
                    record["result"] = result
            except Exception as exc:
                error_code = getattr(exc, "code", "internal-error")
                error_msg = getattr(exc, "message", str(exc))
                with self._lock:
                    record["status"] = "failed"
                    record["completed_at"] = _utc_now()
                    record["error"] = {
                        "code": error_code,
                        "message": error_msg,
                    }
            finally:
                with self._lock:
                    remaining = max(0, self._active_per_user.get(user_key, 1) - 1)
                    if remaining == 0:
                        self._active_per_user.pop(user_key, None)
                    else:
                        self._active_per_user[user_key] = remaining

        self._executor.submit(_runner)
        return {
            "job_id": job_id,
            "job_type": job_type,
            "status": "queued",
            "created_at": created_at,
            "request_id": request_id,
        }

    def get_job(self, job_id: str, *, user_key: str | None = None) -> dict[str, Any] | None:
        """Return a snapshot of the job status, or None if not found / unauthorized."""
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return None
            if user_key is not None and record.get("user_key") != user_key:
                return None
            return {
                "job_id": record["job_id"],
                "job_type": record["job_type"],
                "status": record["status"],
                "created_at": record["created_at"],
                "started_at": record["started_at"],
                "completed_at": record["completed_at"],
                "result": record["result"],
                "error": record["error"],
            }

    def shutdown(self, *, wait: bool = False) -> None:
        self._executor.shutdown(wait=wait, cancel_futures=not wait)


__all__ = [
    "DEFAULT_JOB_WORKERS",
    "DEFAULT_MAX_CONCURRENT_JOBS_PER_USER",
    "JobBusyError",
    "JobManager",
]
