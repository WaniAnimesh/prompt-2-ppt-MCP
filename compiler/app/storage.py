"""Storage interfaces and signed download manager (ENH-08 Phase 2 & ENH-06 remote)."""
from __future__ import annotations

from abc import ABC, abstractmethod
import base64
from collections import deque
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import threading
import time
from typing import Any
import uuid

from . import limits as contract_limits


PROJECT_ID_PATTERN = re.compile(r"^proj_[a-f0-9]{24}$")
VERSION_PATTERN = re.compile(r"^v([1-9][0-9]*)$")
RESERVE_PATTERN = re.compile(r"^\.reserve-v([1-9][0-9]*)\.lock$")

DEFAULT_DOWNLOAD_TTL_SECONDS: int = 600
MAX_DOWNLOAD_TTL_SECONDS: int = 3600
MIN_DOWNLOAD_TTL_SECONDS: int = 1
DEFAULT_DOWNLOAD_RATE_LIMIT: int = 30
DEFAULT_DOWNLOAD_RATE_WINDOW_SECONDS: int = 60


class ProjectFileLock:
    """Cross-thread and cross-process atomic lockfile using O_CREAT | O_EXCL."""

    def __init__(self, lock_path: Path, *, timeout: float = 30.0, stale_after: float = 120.0) -> None:
        self.lock_path = lock_path
        self.timeout = max(0.05, float(timeout))
        self.stale_after = max(5.0, float(stale_after))
        self._acquired = False

    def __enter__(self) -> "ProjectFileLock":
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, f"{os.getpid()}:{threading.get_ident()}".encode("ascii"))
                finally:
                    os.close(fd)
                self._acquired = True
                return self
            except FileExistsError:
                try:
                    age = time.time() - self.lock_path.stat().st_mtime
                    if age > self.stale_after:
                        self.lock_path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out waiting for lock {self.lock_path.name}")
                time.sleep(0.005)
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out waiting for lock {self.lock_path.name}")
                time.sleep(0.005)

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._acquired:
            try:
                self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._acquired = False


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_replace(src: Path, dst: Path, *, max_attempts: int = 25) -> None:
    """Atomically replace dst with src, retrying transient Windows PermissionError."""
    for attempt in range(max_attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt + 1 >= max_attempts:
                raise
            time.sleep(0.005 * (attempt + 1))


def _read_text_with_retry(path: Path, *, max_attempts: int = 10) -> str:
    """Read UTF-8 text from path, retrying transient Windows PermissionError."""
    for attempt in range(max_attempts):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if attempt + 1 >= max_attempts:
                raise
            time.sleep(0.005 * (attempt + 1))
    return path.read_text(encoding="utf-8")


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


class ArtifactStore(ABC):
    """Abstract interface for storing and reading rendered version artifacts."""

    @abstractmethod
    def artifact_path(self, project_id: str, version: str, filename: str) -> Path:
        """Return the resolved path to a stored artifact file."""

    @abstractmethod
    def read_bytes(self, project_id: str, version: str, filename: str) -> bytes:
        """Read raw bytes of a stored artifact."""

    @abstractmethod
    def read_text(self, project_id: str, version: str, filename: str) -> str:
        """Read UTF-8 text of a stored artifact."""

    @abstractmethod
    def list_versions(self, project_id: str) -> list[str]:
        """Return version directory names (newest first)."""

    @abstractmethod
    def read_manifest(self, project_id: str, version: str) -> dict[str, Any] | None:
        """Read manifest.json for a version if present."""

    @abstractmethod
    def read_artifact_index(self, project_id: str, version: str) -> dict[str, dict[str, Any]] | None:
        """Read cached artifact_index.json for a version if present."""

    @abstractmethod
    def delete_version(self, project_id: str, version: str) -> bool:
        """Delete all files for a single version. Returns True if deleted."""

    @abstractmethod
    def delete_project(self, project_id: str) -> bool:
        """Delete all files for a project. Returns True if deleted."""


class MetadataStore(ABC):
    """Abstract interface for project records and per-user project index."""

    @abstractmethod
    def read_project(self, project_id: str) -> dict[str, Any] | None:
        """Read a project record, or None if not found."""

    @abstractmethod
    def write_project(self, project_id: str, record: dict[str, Any]) -> None:
        """Atomically persist a project record and update the index."""

    @abstractmethod
    def delete_project_record(self, project_id: str) -> None:
        """Remove a project from the index."""

    @abstractmethod
    def list_projects(self) -> dict[str, dict[str, Any]]:
        """Return mapping of project_id -> record from index (rebuilding if needed)."""


class LocalArtifactStore(ArtifactStore):
    """Default local filesystem ArtifactStore rooted at ``projects_dir``."""

    def __init__(self, projects_dir: Path) -> None:
        self.projects_dir = projects_dir

    def versions_dir(self, project_id: str) -> Path:
        return self.projects_dir / project_id / "versions"

    def reserve_next_version(self, project_id: str) -> tuple[int, str, Path]:
        """Atomically reserve the next unique sequential version across threads/processes.

        Uses ``os.open(..., O_CREAT | O_EXCL)`` on a reservation file so concurrent
        instances never allocate the same version number.
        """
        vdir = self.versions_dir(project_id)
        vdir.mkdir(parents=True, exist_ok=True)
        while True:
            highest = 0
            try:
                for entry in vdir.iterdir():
                    name = entry.name
                    if match := VERSION_PATTERN.fullmatch(name):
                        highest = max(highest, int(match.group(1)))
                    elif match := RESERVE_PATTERN.fullmatch(name):
                        highest = max(highest, int(match.group(1)))
            except OSError:
                pass
            candidate = highest + 1
            version = f"v{candidate}"
            reserve_path = vdir / f".reserve-{version}.lock"
            if (vdir / version).exists():
                continue
            try:
                fd = os.open(str(reserve_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                if (vdir / version).exists():
                    reserve_path.unlink(missing_ok=True)
                    continue
                return candidate, version, reserve_path
            except FileExistsError:
                continue
            except OSError:
                time.sleep(0.002)

    def artifact_path(self, project_id: str, version: str, filename: str) -> Path:
        output_dir = self.versions_dir(project_id) / version / "output"
        path = (output_dir / filename).resolve()
        if not path.is_relative_to(self.projects_dir) or not path.is_file():
            raise FileNotFoundError(f"Artifact not found: {project_id}/{version}/{filename}")
        return path

    def read_bytes(self, project_id: str, version: str, filename: str) -> bytes:
        return self.artifact_path(project_id, version, filename).read_bytes()

    def read_text(self, project_id: str, version: str, filename: str) -> str:
        return self.artifact_path(project_id, version, filename).read_text(encoding="utf-8")

    def list_versions(self, project_id: str) -> list[str]:
        vdir = self.versions_dir(project_id)
        if not vdir.exists():
            return []
        dirs = sorted(
            (path for path in vdir.iterdir() if VERSION_PATTERN.fullmatch(path.name)),
            key=lambda path: int(path.name[1:]),
            reverse=True,
        )
        return [path.name for path in dirs]

    def read_manifest(self, project_id: str, version: str) -> dict[str, Any] | None:
        manifest_path = self.versions_dir(project_id) / version / "output" / "manifest.json"
        if not manifest_path.is_file():
            return None
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError):
            return None

    def read_artifact_index(self, project_id: str, version: str) -> dict[str, dict[str, Any]] | None:
        index_path = self.versions_dir(project_id) / version / "artifact_index.json"
        if not index_path.is_file():
            return None
        try:
            data = json.loads(index_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError):
            return None

    def delete_version(self, project_id: str, version: str) -> bool:
        version_dir = (self.versions_dir(project_id) / version).resolve()
        if not version_dir.is_relative_to(self.projects_dir) or not version_dir.is_dir():
            return False
        shutil.rmtree(version_dir)
        return True

    def delete_project(self, project_id: str) -> bool:
        project_dir = (self.projects_dir / project_id).resolve()
        if not project_dir.is_relative_to(self.projects_dir) or not project_dir.is_dir():
            return False
        shutil.rmtree(project_dir)
        return True


class LocalMetadataStore(MetadataStore):
    """Default local filesystem MetadataStore maintaining project.json and projects_index.json."""

    def __init__(self, projects_dir: Path) -> None:
        self.projects_dir = projects_dir

    @property
    def index_path(self) -> Path:
        return self.projects_dir / "projects_index.json"

    def read_project(self, project_id: str) -> dict[str, Any] | None:
        path = self.projects_dir / project_id / "project.json"
        if not path.is_file():
            return None
        return json.loads(_read_text_with_retry(path))

    def write_project(self, project_id: str, record: dict[str, Any]) -> None:
        path = self.projects_dir / project_id / "project.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        with ProjectFileLock(path.parent / ".project.lock"):
            temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
            temporary.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
            _atomic_replace(temporary, path)

        with ProjectFileLock(self.projects_dir / ".index.lock"):
            projects = self.list_projects()
            if PROJECT_ID_PATTERN.fullmatch(project_id):
                projects[project_id] = dict(record)
                self._write_index(projects)

    def commit_version_record(self, project_id: str, record: dict[str, Any]) -> dict[str, Any]:
        """Atomically update project.json keeping the highest version_number across concurrent writers."""
        path = self.projects_dir / project_id / "project.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        with ProjectFileLock(path.parent / ".project.lock"):
            existing = self.read_project(project_id)
            merged = dict(record)
            if existing is not None:
                merged["created_at"] = existing.get("created_at", merged.get("created_at"))
                existing_num = int(existing.get("version_number") or 0)
                new_num = int(merged.get("version_number") or 0)
                if existing_num > new_num:
                    merged["version_number"] = existing_num
                    merged["current_version"] = existing.get("current_version")
                    merged["title"] = existing.get("title", merged.get("title"))
                    merged["audience"] = existing.get("audience", merged.get("audience"))
                    merged["slide_count"] = existing.get("slide_count", merged.get("slide_count"))
            temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
            temporary.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
            _atomic_replace(temporary, path)

        with ProjectFileLock(self.projects_dir / ".index.lock"):
            projects = self.list_projects()
            if PROJECT_ID_PATTERN.fullmatch(project_id):
                projects[project_id] = dict(merged)
                self._write_index(projects)
        return merged

    def delete_project_record(self, project_id: str) -> None:
        with ProjectFileLock(self.projects_dir / ".index.lock"):
            projects = self.list_projects()
            if project_id in projects:
                projects.pop(project_id, None)
                self._write_index(projects)

    def list_projects(self) -> dict[str, dict[str, Any]]:
        if self.index_path.is_file():
            try:
                payload = json.loads(_read_text_with_retry(self.index_path))
                projects = payload.get("projects") if isinstance(payload, dict) else None
                if isinstance(projects, dict):
                    return {
                        pid: rec
                        for pid, rec in projects.items()
                        if PROJECT_ID_PATTERN.fullmatch(str(pid)) and isinstance(rec, dict)
                    }
            except (OSError, json.JSONDecodeError):
                pass
        return self.rebuild_index()

    def rebuild_index(self) -> dict[str, dict[str, Any]]:
        if not self.projects_dir.exists():
            return {}
        projects: dict[str, dict[str, Any]] = {}
        for record_path in self.projects_dir.glob("proj_*/project.json"):
            try:
                record = json.loads(_read_text_with_retry(record_path))
                pid = str(record.get("project_id", ""))
                if PROJECT_ID_PATTERN.fullmatch(pid):
                    projects[pid] = record
            except (OSError, json.JSONDecodeError):
                continue
        self._write_index(projects)
        return projects

    def _write_index(self, projects: dict[str, dict[str, Any]]) -> None:
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": contract_limits.SCHEMA_VERSION,
            "updated_at": _utc_now_iso(),
            "projects": projects,
        }
        temporary = self.index_path.with_name(f".{self.index_path.name}.{uuid.uuid4().hex}.tmp")
        temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        _atomic_replace(temporary, self.index_path)


class SignedDownloadManager:
    """HMAC-SHA256 short-lived signed download token issuer and verifier (ENH-06 remote).

    Tokens embed only opaque identifiers (project_id, version, artifact, optional tenant_key,
    expiry, and nonce) — never usernames, emails, or bearer tokens.
    """

    def __init__(
        self,
        *,
        secret: str | bytes | None = None,
        base_url: str | None = None,
        rate_limit_max: int | None = None,
        rate_limit_window_seconds: int | None = None,
    ) -> None:
        env_secret = os.environ.get("LECTUREFORGE_DOWNLOAD_SECRET", "").strip()
        raw_secret = secret if secret is not None else (env_secret or secrets.token_bytes(32))
        self._secret: bytes = raw_secret.encode("utf-8") if isinstance(raw_secret, str) else bytes(raw_secret)
        self._explicit_base_url = base_url.rstrip("/") if base_url else None
        self._explicit_rate_limit_max = rate_limit_max
        self._explicit_rate_limit_window = rate_limit_window_seconds
        self._rate_lock = threading.Lock()
        self._rate_buckets: dict[str, deque[float]] = {}

    @property
    def rate_limit_max(self) -> int:
        if self._explicit_rate_limit_max is not None:
            return self._explicit_rate_limit_max
        raw = os.environ.get("LECTUREFORGE_DOWNLOAD_RATE_LIMIT", "").strip()
        if raw:
            try:
                return max(1, int(raw))
            except ValueError:
                pass
        return DEFAULT_DOWNLOAD_RATE_LIMIT

    @property
    def rate_limit_window_seconds(self) -> int:
        if self._explicit_rate_limit_window is not None:
            return self._explicit_rate_limit_window
        raw = os.environ.get("LECTUREFORGE_DOWNLOAD_RATE_WINDOW_SECONDS", "").strip()
        if raw:
            try:
                return max(1, int(raw))
            except ValueError:
                pass
        return DEFAULT_DOWNLOAD_RATE_WINDOW_SECONDS

    def _resolve_base_url(self) -> str:
        if self._explicit_base_url is not None:
            return self._explicit_base_url
        explicit_env = os.environ.get("LECTUREFORGE_DOWNLOAD_BASE_URL", "").strip().rstrip("/")
        if explicit_env:
            return explicit_env
        public_url = os.environ.get("LECTUREFORGE_PUBLIC_URL", "").strip().rstrip("/")
        if public_url.endswith("/mcp"):
            return public_url[:-4]
        return public_url

    def check_rate_limit(self, rate_key: str, *, now: float | None = None) -> tuple[bool, int]:
        """Check and record one request against the per-user sliding window.

        Returns ``(allowed, retry_after_seconds)``.
        """
        current = time.time() if now is None else float(now)
        window = float(self.rate_limit_window_seconds)
        limit = self.rate_limit_max
        with self._rate_lock:
            bucket = self._rate_buckets.setdefault(rate_key, deque())
            cutoff = current - window
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, int(bucket[0] + window - current) + 1)
                return False, retry_after
            bucket.append(current)
            return True, 0

    def reset_rate_limits(self) -> None:
        with self._rate_lock:
            self._rate_buckets.clear()

    def _sign(self, payload_b64: str) -> str:
        digest = hmac.new(self._secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        return _b64url_encode(digest)

    def issue_token(
        self,
        *,
        project_id: str,
        version: str,
        artifact: str,
        tenant_key: str | None = None,
        ttl_seconds: int = DEFAULT_DOWNLOAD_TTL_SECONDS,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Create a signed download token and URL for an artifact."""
        current = time.time() if now is None else float(now)
        expires_ts = int(current) + int(ttl_seconds)
        payload = {
            "p": project_id,
            "v": version,
            "a": artifact,
            "t": tenant_key or "",
            "exp": expires_ts,
            "n": secrets.token_hex(8),
        }
        payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        payload_b64 = _b64url_encode(payload_bytes)
        sig_b64 = self._sign(payload_b64)
        token = f"{payload_b64}.{sig_b64}"

        base = self._resolve_base_url()
        download_url = f"{base}/download/{token}" if base else f"/download/{token}"
        expires_at = datetime.fromtimestamp(expires_ts, tz=timezone.utc).isoformat()
        return {
            "token": token,
            "download_url": download_url,
            "expires_at": expires_at,
            "ttl_seconds": int(ttl_seconds),
        }

    def verify_token(self, token: str, *, now: float | None = None) -> tuple[dict[str, Any] | None, str | None]:
        """Verify token signature and expiry.

        Returns ``(payload, None)`` when valid, ``(None, "expired")`` when expired,
        or ``(None, "invalid")`` when malformed or signature verification fails.
        """
        if not token or "." not in token:
            return None, "invalid"
        parts = token.split(".")
        if len(parts) != 2:
            return None, "invalid"
        payload_b64, sig_b64 = parts
        expected_sig = self._sign(payload_b64)
        if not hmac.compare_digest(sig_b64, expected_sig):
            return None, "invalid"
        try:
            payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        except Exception:
            return None, "invalid"
        if not isinstance(payload, dict):
            return None, "invalid"
        exp = payload.get("exp")
        if not isinstance(exp, int):
            return None, "invalid"
        current = time.time() if now is None else float(now)
        if current > float(exp):
            return None, "expired"
        if not payload.get("p") or not payload.get("v") or not payload.get("a"):
            return None, "invalid"
        return payload, None


__all__ = [
    "ArtifactStore",
    "DEFAULT_DOWNLOAD_RATE_LIMIT",
    "DEFAULT_DOWNLOAD_RATE_WINDOW_SECONDS",
    "DEFAULT_DOWNLOAD_TTL_SECONDS",
    "LocalArtifactStore",
    "LocalMetadataStore",
    "MAX_DOWNLOAD_TTL_SECONDS",
    "MIN_DOWNLOAD_TTL_SECONDS",
    "MetadataStore",
    "ProjectFileLock",
    "SignedDownloadManager",
]
