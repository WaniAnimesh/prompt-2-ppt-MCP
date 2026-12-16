from __future__ import annotations

import concurrent.futures
import hashlib
import inspect
import json
import mimetypes
import os
import re
import shutil
import sysconfig
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import quote

import compiler
from . import limits as contract_limits
from . import validation as validation_module
from .diff import diff_presentations
from .errors import ValidationIssue
from .export import compile_project
from .jobs import JobBusyError, JobManager
from .logging_utils import log_event, new_request_id
from .metrics import METRICS
from .models import PresentationSpec
from .preview import PreviewService
from .revisions import RevisionError, apply_slide_operations, compute_slide_hash
from .storage import (
    ArtifactStore,
    DEFAULT_DOWNLOAD_TTL_SECONDS,
    LocalArtifactStore,
    LocalMetadataStore,
    MAX_DOWNLOAD_TTL_SECONDS,
    MIN_DOWNLOAD_TTL_SECONDS,
    MetadataStore,
    SignedDownloadManager,
)


PROJECT_ID_PATTERN = re.compile(r"^proj_[a-f0-9]{24}$")
VERSION_PATTERN = re.compile(r"^v([1-9][0-9]*)$")
EXAMPLE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
WINDOWS_PATH_PATTERN = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")

ARTIFACT_FILES = {
    "powerpoint": "lecture.pptx",
    "source_bundle": "source_bundle.zip",
    "presentation_ir": "lecture.json",
    "manifest": "manifest.json",
    "validation": "validation.json",
    "python_source": "lecture.py",
}

ARTIFACT_MEDIA_TYPES = {
    "powerpoint": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "source_bundle": "application/zip",
    "presentation_ir": "application/json",
    "manifest": "application/json",
    "validation": "application/json",
    "python_source": "text/x-python",
}

MOUNT_HINT = "Open the data folder that you mounted."
DEFAULT_RENDERER_PROFILES = ("template_v2", "structured_v1", "legacy_v1")


class ServiceError(ValueError):
    """Structured service error carrying a stable code and optional request_id."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        suggestion: str = "",
        request_id: str | None = None,
        retry_after_seconds: int | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.suggestion = suggestion
        self.request_id = request_id
        self.retry_after_seconds = retry_after_seconds
        self.details = details or {}
        formatted = f"[{code}] {message}"
        if request_id:
            formatted = f"{formatted} (request_id={request_id})"
        super().__init__(formatted)

    def to_dict(self, *, request_id: str | None = None) -> dict[str, Any]:
        rid = request_id or self.request_id
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "suggestion": self.suggestion,
        }
        if rid:
            payload["request_id"] = rid
        if self.retry_after_seconds is not None:
            payload["retry_after_seconds"] = self.retry_after_seconds
        if self.details:
            payload["details"] = self.details
        return payload


class ServiceNotFoundError(FileNotFoundError):
    """Structured not-found error carrying a stable code and optional request_id."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        suggestion: str = "",
        request_id: str | None = None,
    ) -> None:
        self.code = code
        self.message = message
        self.suggestion = suggestion
        self.request_id = request_id
        formatted = f"[{code}] {message}"
        if request_id:
            formatted = f"{formatted} (request_id={request_id})"
        super().__init__(formatted)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = int(str(raw).strip())
    except ValueError:
        return default
    return max(minimum, value)


def _env_optional_int(name: str) -> int | None:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return None
    try:
        value = int(str(raw).strip())
    except ValueError:
        return None
    return value if value > 0 else None


def _env_float(name: str, default: float, *, minimum: float = 0.0) -> float:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        value = float(str(raw).strip())
    except ValueError:
        return default
    return max(minimum, value)


def _map_host_path(host_root: str, relative_posix: str) -> tuple[str, str | None]:
    """Map a data-dir-relative POSIX path to a host path and file URI."""
    cleaned_root = host_root.strip()
    if WINDOWS_PATH_PATTERN.match(cleaned_root):
        mapped = PureWindowsPath(cleaned_root) / PurePosixPath(relative_posix)
        host_path = str(mapped)
        posix_str = mapped.as_posix()
        if posix_str.startswith("//"):
            file_uri = "file:" + quote(posix_str, safe="/:")
        else:
            file_uri = "file:///" + quote(posix_str.lstrip("/"), safe="/:")
        return host_path, file_uri

    mapped_posix = PurePosixPath(cleaned_root) / PurePosixPath(relative_posix)
    host_path = str(mapped_posix)
    file_uri = "file://" + quote(host_path, safe="/") if host_path.startswith("/") else None
    return host_path, file_uri


def _invoke_compile_project(
    spec: PresentationSpec,
    output_dir: Path,
    *,
    project_id: str | None = None,
    version: str | None = None,
    renderer_profile: str | None = None,
) -> dict[str, Any]:
    """Call compile_project, forwarding provenance and renderer_profile when supported."""
    sig = inspect.signature(compile_project)
    kwargs: dict[str, Any] = {}
    if project_id is not None and "project_id" in sig.parameters:
        kwargs["project_id"] = project_id
    if version is not None and "version" in sig.parameters:
        kwargs["version"] = version
    if renderer_profile is not None and "renderer_profile" in sig.parameters:
        kwargs["renderer_profile"] = renderer_profile
    return compile_project(spec, output_dir, **kwargs)


def bundled_asset(category: str, filename: str) -> Path:
    """Locate an asset in a source checkout or an installed wheel."""
    source_root = Path(__file__).resolve().parents[2]
    candidates = [
        source_root / category / filename,
        Path(sysconfig.get_path("data")) / "share" / "lectureforge" / category / filename,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"Bundled LectureForge asset was not found: {category}/{filename}")


class PresentationService:
    """Cloud-independent application service exposed through MCP.

    The service accepts complete Presentation IR from the connected model,
    validates it, renders immutable versions, and confines all model-selected
    identifiers to an application-owned data directory.
    """

    def __init__(
        self,
        data_dir: str | Path | None = None,
        *,
        expose_local_paths: bool = True,
        host_data_dir: str | Path | None = None,
        max_slides: int | None = None,
        max_ir_bytes: int | None = None,
        max_versions_per_project: int | None = None,
        max_projects_per_user: int | None = None,
        render_timeout_seconds: float | None = None,
        lock_timeout_seconds: float | None = None,
        retention_max_versions: int | None = None,
        tenant_hash: str | None = None,
        tenant_key: str | None = None,
        artifact_store: ArtifactStore | None = None,
        metadata_store: MetadataStore | None = None,
        download_manager: SignedDownloadManager | None = None,
        job_manager: JobManager | None = None,
        preview_service: PreviewService | None = None,
    ):
        configured = data_dir or os.environ.get("LECTUREFORGE_DATA_DIR")
        if configured is None:
            configured = Path(__file__).resolve().parents[2] / "local-data" / "mcp"
        self.data_dir = Path(configured).expanduser().resolve()
        self.projects_dir = self.data_dir / "projects"
        self.expose_local_paths = expose_local_paths
        self._explicit_host_data_dir = str(host_data_dir).strip() if host_data_dir is not None else None
        self._explicit_max_slides = max_slides
        self._explicit_max_ir_bytes = max_ir_bytes
        self._explicit_max_versions_per_project = max_versions_per_project
        self._explicit_max_projects_per_user = max_projects_per_user
        self._explicit_render_timeout_seconds = render_timeout_seconds
        self._explicit_lock_timeout_seconds = lock_timeout_seconds
        self._explicit_retention_max_versions = retention_max_versions
        self.tenant_hash = tenant_hash
        self.tenant_key = tenant_key
        self.artifact_store: ArtifactStore = artifact_store or LocalArtifactStore(self.projects_dir)
        self.metadata_store: MetadataStore = metadata_store or LocalMetadataStore(self.projects_dir)
        self.download_manager: SignedDownloadManager = download_manager or SignedDownloadManager()
        self.job_manager: JobManager = job_manager or JobManager()
        self.preview_service: PreviewService = preview_service or PreviewService(self.data_dir / ".preview_cache")
        self._write_lock = threading.Lock()

    @property
    def max_slides(self) -> int:
        if self._explicit_max_slides is not None:
            return self._explicit_max_slides
        return _env_int("LECTUREFORGE_MAX_SLIDES", contract_limits.MAX_SLIDES)

    @property
    def max_ir_bytes(self) -> int:
        if self._explicit_max_ir_bytes is not None:
            return self._explicit_max_ir_bytes
        return _env_int("LECTUREFORGE_MAX_IR_BYTES", contract_limits.MAX_IR_BYTES)

    @property
    def max_versions_per_project(self) -> int:
        if self._explicit_max_versions_per_project is not None:
            return self._explicit_max_versions_per_project
        return _env_int("LECTUREFORGE_MAX_VERSIONS_PER_PROJECT", contract_limits.MAX_VERSIONS_PER_PROJECT)

    @property
    def max_projects_per_user(self) -> int:
        if self._explicit_max_projects_per_user is not None:
            return self._explicit_max_projects_per_user
        return _env_int("LECTUREFORGE_MAX_PROJECTS_PER_USER", contract_limits.MAX_PROJECTS_PER_USER)

    @property
    def render_timeout_seconds(self) -> float:
        if self._explicit_render_timeout_seconds is not None:
            return float(self._explicit_render_timeout_seconds)
        return _env_float("LECTUREFORGE_RENDER_TIMEOUT_SECONDS", float(contract_limits.RENDER_TIMEOUT_SECONDS), minimum=0.1)

    @property
    def lock_timeout_seconds(self) -> float:
        if self._explicit_lock_timeout_seconds is not None:
            return float(self._explicit_lock_timeout_seconds)
        return _env_float("LECTUREFORGE_LOCK_TIMEOUT_SECONDS", 2.0, minimum=0.0)

    @property
    def retention_max_versions(self) -> int | None:
        if self._explicit_retention_max_versions is not None:
            return self._explicit_retention_max_versions if self._explicit_retention_max_versions > 0 else None
        return _env_optional_int("LECTUREFORGE_RETENTION_MAX_VERSIONS")

    def _resolve_host_data_dir(self) -> str | None:
        if self._explicit_host_data_dir is not None:
            return self._explicit_host_data_dir or None
        raw = os.environ.get("LECTUREFORGE_HOST_DATA_DIR", "").strip()
        return raw or None

    def _user_key(self) -> str:
        return self.tenant_key or "local"

    def check_readiness(self) -> tuple[bool, dict[str, Any]]:
        """Check whether the storage directory is accessible and writable."""
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            probe = self.data_dir / f".ready-{uuid.uuid4().hex}.tmp"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return True, {
                "status": "ready",
                "service": "lectureforge-mcp",
                "version": getattr(compiler, "__version__", "1.0.0"),
                "storage": "ok",
            }
        except OSError as exc:
            return False, {
                "status": "not_ready",
                "service": "lectureforge-mcp",
                "version": getattr(compiler, "__version__", "1.0.0"),
                "storage": "error",
                "reason": type(exc).__name__,
            }

    def get_limits(self) -> dict[str, Any]:
        """Return active contract and service limits reflecting any env overrides."""
        data = contract_limits.get_limits()
        data["deck"]["max_slides"] = self.max_slides
        data["deck"]["max_ir_bytes"] = self.max_ir_bytes
        data["service"]["max_versions_per_project"] = self.max_versions_per_project
        data["service"]["max_projects_per_user"] = self.max_projects_per_user
        data["service"]["max_tenant_services"] = _env_int(
            "LECTUREFORGE_MAX_TENANT_SERVICES", contract_limits.MAX_TENANT_SERVICES
        )
        data["service"]["render_timeout_seconds"] = self.render_timeout_seconds
        data["service"]["download_default_ttl_seconds"] = DEFAULT_DOWNLOAD_TTL_SECONDS
        data["service"]["download_max_ttl_seconds"] = MAX_DOWNLOAD_TTL_SECONDS
        if self.retention_max_versions is not None:
            data["service"]["retention_max_versions"] = self.retention_max_versions
        return data

    def get_server_info(self, *, request_id: str | None = None) -> dict[str, Any]:
        """Return server version, schema version, renderer profile, limits, metrics, and features."""
        rid = request_id or new_request_id()
        return {
            "request_id": rid,
            "service": "lectureforge-mcp",
            "version": getattr(compiler, "__version__", "1.0.0"),
            "schema_version": contract_limits.SCHEMA_VERSION,
            "renderer_profile": contract_limits.RENDERER_PROFILE,
            "limits_uri": contract_limits.LIMITS_URI,
            "limits": self.get_limits(),
            "metrics": METRICS.snapshot(),
            "features": {
                "preview": True,
                "visual_preview": True,
                "equations": "omml-with-fallback",
                "omml_equations": True,
                "template_v2": True,
                "fit_engine": True,
                "signed_downloads": True,
                "version_diff": True,
                "slide_operations": True,
                "async_jobs": True,
            },
        }

    def _check_ir_limits(self, deck: Any) -> list[dict[str, Any]]:
        """Enforce hard IR byte-size and slide-count limits before parsing or rendering."""
        issues: list[dict[str, Any]] = []
        try:
            encoded_size = len(json.dumps(deck, ensure_ascii=False, allow_nan=True).encode("utf-8"))
        except (TypeError, ValueError):
            encoded_size = 0

        if encoded_size > self.max_ir_bytes:
            issues.append(
                ValidationIssue(
                    code="limit-exceeded",
                    severity="error",
                    path="",
                    message=(
                        f"Presentation IR size ({encoded_size} bytes) exceeds the maximum "
                        f"allowed {self.max_ir_bytes} bytes."
                    ),
                    suggestion="Reduce text volume or split the deck into smaller presentations.",
                ).to_dict()
            )

        if isinstance(deck, dict):
            slides = deck.get("slides")
            if isinstance(slides, list) and len(slides) > self.max_slides:
                issues.append(
                    ValidationIssue(
                        code="limit-exceeded",
                        severity="error",
                        path="/slides",
                        message=(
                            f"Presentation has {len(slides)} slides, exceeding the maximum "
                            f"allowed {self.max_slides} slides."
                        ),
                        suggestion=f"Reduce the deck to {self.max_slides} slides or fewer.",
                    ).to_dict()
                )
        return issues

    def _validate_renderer_profile(self, renderer_profile: str | None, *, request_id: str) -> str:
        profile = renderer_profile if renderer_profile is not None else contract_limits.RENDERER_PROFILE
        supported = getattr(contract_limits, "SUPPORTED_RENDERER_PROFILES", DEFAULT_RENDERER_PROFILES)
        if profile not in supported:
            raise ServiceError(
                "unsupported-renderer-profile",
                f"Unsupported renderer_profile '{profile}'. Choose one of: {', '.join(supported)}.",
                suggestion=f"Use '{contract_limits.RENDERER_PROFILE}' or another supported profile.",
                request_id=request_id,
            )
        return str(profile)

    def validate(
        self,
        deck: dict[str, Any],
        *,
        include_canonical: bool = False,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        rid = request_id or new_request_id()
        limit_errors = self._check_ir_limits(deck)
        if limit_errors:
            return {
                "valid": False,
                "request_id": rid,
                "schema_version": contract_limits.SCHEMA_VERSION,
                "limits_uri": contract_limits.LIMITS_URI,
                "issues": limit_errors,
                "errors": limit_errors,
                "warnings": [],
            }

        validate_ir = getattr(validation_module, "validate_presentation_ir", None)
        if callable(validate_ir):
            result = validate_ir(deck, include_canonical=include_canonical)
            result["request_id"] = rid
            result.setdefault("schema_version", contract_limits.SCHEMA_VERSION)
            result.setdefault("limits_uri", contract_limits.LIMITS_URI)
            result.setdefault("warnings", [item for item in result.get("issues", []) if item.get("severity") == "warning"])
            return result

        # Fallback path if validate_presentation_ir is not yet present.
        try:
            spec = PresentationSpec.from_dict(deck)
            issues = [item.to_dict() for item in validation_module.validate_content(spec)]
            errors = [item for item in issues if item["severity"] == "error"]
            warnings = [item for item in issues if item["severity"] == "warning"]
            result = {
                "valid": not errors,
                "request_id": rid,
                "schema_version": contract_limits.SCHEMA_VERSION,
                "limits_uri": contract_limits.LIMITS_URI,
                "title": spec.title,
                "audience": spec.audience,
                "slide_count": len(spec.slides),
                "slide_types": [slide.type for slide in spec.slides],
                "issues": issues,
                "errors": errors,
                "warnings": warnings,
            }
            if include_canonical:
                result["canonical_ir"] = spec.to_dict()
            return result
        except Exception as exc:
            error_item = ValidationIssue(
                code="invalid-ir",
                severity="error",
                message=str(exc),
                slide_id=None,
                path="",
                suggestion="Check the Presentation IR against lectureforge://schema/presentation.",
            ).to_dict()
            return {
                "valid": False,
                "request_id": rid,
                "schema_version": contract_limits.SCHEMA_VERSION,
                "limits_uri": contract_limits.LIMITS_URI,
                "issues": [error_item],
                "errors": [error_item],
                "warnings": [],
            }

    def render(
        self,
        deck: dict[str, Any],
        *,
        project_id: str | None = None,
        expected_base_version: str | None = None,
        renderer_profile: str | None = None,
        async_mode: bool = False,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        rid = request_id or new_request_id()
        active_profile = self._validate_renderer_profile(renderer_profile, request_id=rid)

        # 1. Enforce deck limits BEFORE any parsing or render work (ENH-08 AC-1).
        limit_errors = self._check_ir_limits(deck)
        if limit_errors:
            raise ServiceError(
                "limit-exceeded",
                limit_errors[0]["message"],
                suggestion=limit_errors[0].get("suggestion", ""),
                request_id=rid,
                details={"errors": limit_errors},
            )

        # 2. Validate IR before acquiring locks or scheduling background work.
        validation_result = self.validate(deck, include_canonical=True, request_id=rid)
        if not validation_result.get("valid"):
            errors = validation_result.get("errors", [])
            first = errors[0] if errors else {"code": "invalid-ir", "message": "Presentation IR has validation errors"}
            summary = "; ".join(item.get("message", "") for item in errors[:5])
            raise ServiceError(
                str(first.get("code", "invalid-ir")),
                f"Presentation IR has validation errors: {summary}",
                suggestion=str(first.get("suggestion", "")),
                request_id=rid,
                details={"errors": errors},
            )

        if async_mode:
            try:
                return self.job_manager.submit_job(
                    "render_presentation",
                    self._user_key(),
                    lambda: self._render_sync(
                        deck,
                        validation_result=validation_result,
                        project_id=project_id,
                        expected_base_version=expected_base_version,
                        renderer_profile=active_profile,
                        request_id=rid,
                    ),
                    request_id=rid,
                )
            except JobBusyError as exc:
                raise ServiceError(
                    "service-busy",
                    str(exc),
                    suggestion="Wait briefly for an existing job to finish and retry.",
                    request_id=rid,
                    retry_after_seconds=exc.retry_after_seconds,
                ) from exc

        return self._render_sync(
            deck,
            validation_result=validation_result,
            project_id=project_id,
            expected_base_version=expected_base_version,
            renderer_profile=active_profile,
            request_id=rid,
        )

    def _render_sync(
        self,
        deck: dict[str, Any],
        *,
        validation_result: dict[str, Any],
        project_id: str | None,
        expected_base_version: str | None,
        renderer_profile: str,
        request_id: str,
    ) -> dict[str, Any]:
        canonical_ir = validation_result.get("canonical_ir", deck)
        spec = PresentationSpec.from_dict(canonical_ir)

        # Brief lock around project lookup + atomic version reservation (O_CREAT | O_EXCL).
        # Compilation runs outside _write_lock so parallel renders across instances never block each other.
        acquired = self._write_lock.acquire(timeout=self.lock_timeout_seconds)
        if not acquired:
            raise ServiceError(
                "service-busy",
                "Another render or write operation is currently in progress.",
                suggestion="Wait a few seconds and retry the request.",
                request_id=request_id,
                retry_after_seconds=5,
            )

        reserve_path: Path | None = None
        try:
            record: dict[str, Any] | None = None
            base_version: str | None = None
            base_ir: dict[str, Any] | None = None
            is_new_project = project_id is None
            if is_new_project:
                existing_projects = self.metadata_store.list_projects()
                if len(existing_projects) >= self.max_projects_per_user:
                    raise ServiceError(
                        "limit-exceeded",
                        f"Project limit reached ({self.max_projects_per_user} projects per user).",
                        suggestion="Delete an unused project with delete_project before creating a new one.",
                        request_id=request_id,
                    )
                project_id = "proj_" + uuid.uuid4().hex[:24]
            else:
                project_id = self._validate_project_id(project_id, request_id=request_id)
                record = self._read_record(project_id, request_id=request_id)
                base_version = str(record.get("current_version") or "") or None

            if expected_base_version is not None:
                if record is None:
                    raise ServiceError(
                        "stale-revision",
                        "expected_base_version can only be used with an existing project",
                        suggestion="Omit expected_base_version when creating a new project.",
                        request_id=request_id,
                    )
                expected_base_version = self._validate_version(expected_base_version, request_id=request_id)
                actual = str(record.get("current_version", ""))
                if actual != expected_base_version:
                    raise ServiceError(
                        "stale-revision",
                        f"Stale revision: expected base {expected_base_version}, but the current version is {actual or 'missing'}",
                        suggestion="Call get_project and get_presentation_ir to fetch the latest version, then retry.",
                        request_id=request_id,
                    )

            if base_version is not None:
                try:
                    base_ir = self.get_presentation_ir(project_id, base_version)
                except (FileNotFoundError, OSError, json.JSONDecodeError):
                    base_ir = None

            project_dir = self.projects_dir / project_id
            versions_dir = project_dir / "versions"

            existing_version_count = self._count_versions(versions_dir)
            if existing_version_count >= self.max_versions_per_project:
                raise ServiceError(
                    "limit-exceeded",
                    f"Version limit reached ({self.max_versions_per_project} versions for project {project_id}).",
                    suggestion="Delete older versions with delete_version before rendering a new version.",
                    request_id=request_id,
                )

            if isinstance(self.artifact_store, LocalArtifactStore):
                version_number, version, reserve_path = self.artifact_store.reserve_next_version(project_id)
            else:
                version_number = self._next_version_number(versions_dir)
                version = f"v{version_number}"
        finally:
            self._write_lock.release()

        final_version_dir = versions_dir / version
        staging_dir = versions_dir / f".staging-{version}-{uuid.uuid4().hex}"
        output_dir = staging_dir / "output"

        try:
            manifest = self._compile_with_timeout(
                spec,
                output_dir,
                project_id=project_id,
                version=version,
                renderer_profile=renderer_profile,
                request_id=request_id,
            )
            artifact_index = self._build_artifact_index(output_dir, manifest)
            (staging_dir / "artifact_index.json").write_text(
                json.dumps(artifact_index, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            final_version_dir.parent.mkdir(parents=True, exist_ok=True)
            if final_version_dir.exists():
                raise ServiceError(
                    "render-failed",
                    f"Version already exists: {version}",
                    request_id=request_id,
                )
            staging_dir.replace(final_version_dir)
        except Exception:
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)
            raise
        finally:
            if reserve_path is not None:
                try:
                    reserve_path.unlink(missing_ok=True)
                except OSError:
                    pass

        now = _utc_now()
        new_record = {
            "project_id": project_id,
            "created_at": record.get("created_at", now) if record else now,
            "title": spec.title,
            "audience": spec.audience,
            "slide_count": len(spec.slides),
            "status": "COMPLETED",
            "current_version": version,
            "version_number": version_number,
            "updated_at": now,
        }
        if isinstance(self.metadata_store, LocalMetadataStore):
            self.metadata_store.commit_version_record(project_id, new_record)
        else:
            self.metadata_store.write_project(project_id, new_record)

        self._apply_retention(project_id, versions_dir, request_id=request_id)
        METRICS.record_render(slide_count=len(spec.slides), version_count=version_number)

        warnings = list(validation_result.get("warnings", []))
        for item in manifest.get("warnings", []):
            if item not in warnings:
                warnings.append(item)

        response: dict[str, Any] = {
            "request_id": request_id,
            "status": "COMPLETED",
            "project_id": project_id,
            "version": version,
            "title": spec.title,
            "slide_count": len(spec.slides),
            "schema_version": contract_limits.SCHEMA_VERSION,
            "renderer_profile": manifest.get("renderer_profile", renderer_profile),
            "warnings": warnings,
            "manifest": manifest,
            "artifacts": self._artifact_catalog(project_id, version, artifact_index=artifact_index),
        }
        if base_version is not None and base_ir is not None:
            response["base_version"] = base_version
            response["diff"] = diff_presentations(base_ir, spec.to_dict())
        return response

    def revise_slides(
        self,
        project_id: str,
        expected_base_version: str,
        operations: list[dict[str, Any]],
        *,
        dry_run: bool = False,
        renderer_profile: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Apply targeted slide operations by slide_id with optimistic base-version check (ENH-07)."""
        rid = request_id or new_request_id()
        project_id = self._validate_project_id(project_id, request_id=rid)
        expected_base_version = self._validate_version(expected_base_version, request_id=rid)
        record = self._read_record(project_id, request_id=rid)
        actual = str(record.get("current_version", ""))
        if actual != expected_base_version:
            raise ServiceError(
                "stale-revision",
                f"Stale revision: expected base {expected_base_version}, but the current version is {actual or 'missing'}",
                suggestion="Call get_project and get_presentation_ir to fetch the latest version, then retry.",
                request_id=rid,
            )

        base_ir = self.get_presentation_ir(project_id, expected_base_version)
        base_hashes = {
            str(slide["id"]): compute_slide_hash(slide)
            for slide in base_ir.get("slides", [])
            if isinstance(slide, dict) and slide.get("id") is not None
        }

        try:
            revised_ir, touched_ids = apply_slide_operations(base_ir, operations)
        except RevisionError as exc:
            raise ServiceError(
                exc.code,
                exc.message,
                suggestion=exc.suggestion,
                request_id=rid,
            ) from exc

        validation_result = self.validate(revised_ir, include_canonical=True, request_id=rid)
        if not validation_result.get("valid"):
            errors = validation_result.get("errors", [])
            first = errors[0] if errors else {"code": "invalid-ir", "message": "Revised IR has validation errors"}
            summary = "; ".join(item.get("message", "") for item in errors[:5])
            raise ServiceError(
                str(first.get("code", "invalid-ir")),
                f"Revised Presentation IR has validation errors: {summary}",
                suggestion=str(first.get("suggestion", "")),
                request_id=rid,
                details={"errors": errors},
            )

        canonical_revised = validation_result.get("canonical_ir", revised_ir)
        revised_hashes = {
            str(slide["id"]): compute_slide_hash(slide)
            for slide in revised_ir.get("slides", [])
            if isinstance(slide, dict) and slide.get("id") is not None
        }
        untouched_slide_hashes = {
            sid: revised_hashes[sid]
            for sid in revised_hashes
            if sid in base_hashes and sid not in touched_ids
        }
        untouched_preserved = all(base_hashes[sid] == digest for sid, digest in untouched_slide_hashes.items())
        diff = diff_presentations(base_ir, canonical_revised)

        if dry_run:
            return {
                "request_id": rid,
                "dry_run": True,
                "valid": True,
                "project_id": project_id,
                "base_version": expected_base_version,
                "operations_applied": len(operations),
                "diff": diff,
                "untouched_slides_preserved": untouched_preserved,
                "untouched_slide_hashes": untouched_slide_hashes,
                "warnings": validation_result.get("warnings", []),
            }

        rendered = self.render(
            revised_ir,
            project_id=project_id,
            expected_base_version=expected_base_version,
            renderer_profile=renderer_profile,
            request_id=rid,
        )
        rendered["dry_run"] = False
        rendered["operations_applied"] = len(operations)
        rendered["untouched_slides_preserved"] = untouched_preserved
        rendered["untouched_slide_hashes"] = untouched_slide_hashes
        return rendered

    def preview_presentation(
        self,
        project_id: str,
        version: str = "latest",
        *,
        slides: list[int] | None = None,
        contact_sheet: bool = False,
        async_mode: bool = False,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Render advisory PNG slide previews cached by version hash (never blocks validate/render)."""
        rid = request_id or new_request_id()
        project_id = self._validate_project_id(project_id, request_id=rid)
        resolved_version = self._resolve_version(project_id, version, request_id=rid)
        pptx_path = self.artifact_path(project_id, resolved_version, "powerpoint", request_id=rid)
        ir_path = self.artifact_path(project_id, resolved_version, "presentation_ir", request_id=rid)

        manifest = self.artifact_store.read_manifest(project_id, resolved_version) or {}
        cache_key = (
            str(manifest.get("files", {}).get("lecture.pptx") or "")
            or str(manifest.get("ir_sha256") or "")
            or _sha256(pptx_path)
        )

        def _do_preview() -> dict[str, Any]:
            try:
                ir = json.loads(ir_path.read_text(encoding="utf-8"))
                result = self.preview_service.render_preview(
                    project_id=project_id,
                    version=resolved_version,
                    pptx_path=pptx_path,
                    ir=ir,
                    cache_key=cache_key,
                    slides=slides,
                    contact_sheet=contact_sheet,
                )
                result["request_id"] = rid
                return result
            except Exception as exc:
                raise ServiceError(
                    "preview-failed",
                    f"Visual preview failed: {exc}",
                    suggestion="Verify the rendered PPTX artifact exists and retry.",
                    request_id=rid,
                ) from exc

        if async_mode:
            try:
                return self.job_manager.submit_job(
                    "preview_presentation",
                    self._user_key(),
                    _do_preview,
                    request_id=rid,
                )
            except JobBusyError as exc:
                raise ServiceError(
                    "service-busy",
                    str(exc),
                    suggestion="Wait briefly for an existing job to finish and retry.",
                    request_id=rid,
                    retry_after_seconds=exc.retry_after_seconds,
                ) from exc

        return _do_preview()

    def get_job_status(self, job_id: str, *, request_id: str | None = None) -> dict[str, Any]:
        """Return status and result/error for an asynchronous render or preview job."""
        rid = request_id or new_request_id()
        job = self.job_manager.get_job(str(job_id), user_key=self._user_key())
        if job is None:
            raise ServiceNotFoundError(
                "job-not-found",
                f"Job not found: {job_id}",
                suggestion="Verify the job_id returned by render_presentation or preview_presentation.",
                request_id=rid,
            )
        return {"request_id": rid, **job}

    def _compile_with_timeout(
        self,
        spec: PresentationSpec,
        output_dir: Path,
        *,
        project_id: str,
        version: str,
        renderer_profile: str,
        request_id: str,
    ) -> dict[str, Any]:
        """Run compile_project with timeout protection."""
        timeout = self.render_timeout_seconds
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="lf-render")
        future = executor.submit(
            _invoke_compile_project,
            spec,
            output_dir,
            project_id=project_id,
            version=version,
            renderer_profile=renderer_profile,
        )
        try:
            manifest = future.result(timeout=timeout)
            executor.shutdown(wait=False)
            return manifest
        except concurrent.futures.TimeoutError as exc:
            executor.shutdown(wait=False, cancel_futures=True)
            raise ServiceError(
                "render-timeout",
                f"Presentation rendering timed out after {timeout:.1f}s.",
                suggestion="Reduce deck size or complexity and retry.",
                request_id=request_id,
                retry_after_seconds=5,
            ) from exc
        except ServiceError:
            executor.shutdown(wait=False)
            raise
        except Exception as exc:
            executor.shutdown(wait=False)
            raise ServiceError(
                "render-failed",
                f"Presentation rendering failed: {exc}",
                suggestion="Run validate_presentation first or report the request_id.",
                request_id=request_id,
            ) from exc

    def _apply_retention(self, project_id: str, versions_dir: Path, *, request_id: str) -> None:
        """Prune oldest versions if LECTUREFORGE_RETENTION_MAX_VERSIONS is configured."""
        keep = self.retention_max_versions
        if keep is None or not versions_dir.exists():
            return
        version_dirs = sorted(
            (path for path in versions_dir.iterdir() if VERSION_PATTERN.fullmatch(path.name)),
            key=lambda path: int(path.name[1:]),
            reverse=True,
        )
        for stale_dir in version_dirs[keep:]:
            shutil.rmtree(stale_dir, ignore_errors=True)
            log_event(
                level="INFO",
                event="retention_prune",
                request_id=request_id,
                tool="render_presentation",
                outcome="ok",
                tenant_hash=self.tenant_hash,
            )

    def list_projects(self, *, request_id: str | None = None) -> dict[str, Any]:
        rid = request_id or new_request_id()
        indexed = self.metadata_store.list_projects()
        projects = sorted(
            indexed.values(),
            key=lambda item: str(item.get("updated_at", "")),
            reverse=True,
        )
        return {"request_id": rid, "projects": projects}

    def get_project(self, project_id: str, *, request_id: str | None = None) -> dict[str, Any]:
        rid = request_id or new_request_id()
        project_id = self._validate_project_id(project_id, request_id=rid)
        record = self._read_record(project_id, request_id=rid)
        versions = self.list_versions(project_id, request_id=rid)["versions"]
        current_version = record.get("current_version")
        current_artifacts: dict[str, Any] = {}
        if current_version:
            matched = next((item for item in versions if item.get("version") == current_version), None)
            if matched is not None:
                current_artifacts = matched.get("artifacts", {})
            else:
                current_artifacts = self._artifact_catalog(project_id, current_version)
        return {
            "request_id": rid,
            **record,
            "versions": versions,
            "current_artifacts": current_artifacts,
        }

    def list_versions(self, project_id: str, *, request_id: str | None = None) -> dict[str, Any]:
        rid = request_id or new_request_id()
        project_id = self._validate_project_id(project_id, request_id=rid)
        self._read_record(project_id, request_id=rid)
        versions: list[dict[str, Any]] = []
        for version_name in self.artifact_store.list_versions(project_id):
            manifest = self.artifact_store.read_manifest(project_id, version_name)
            if manifest is None:
                continue
            versions.append(
                {
                    "version": version_name,
                    "status": manifest.get("status"),
                    "generated_at": manifest.get("generated_at"),
                    "title": manifest.get("title"),
                    "slide_count": manifest.get("slide_count"),
                    "artifacts": self._artifact_catalog(project_id, version_name, manifest=manifest),
                }
            )
        return {"request_id": rid, "project_id": project_id, "versions": versions}

    def diff_versions(
        self,
        project_id: str,
        from_version: str,
        to_version: str = "latest",
        *,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Diff two rendered versions of a project by slide_id and changed fields."""
        rid = request_id or new_request_id()
        project_id = self._validate_project_id(project_id, request_id=rid)
        self._read_record(project_id, request_id=rid)
        resolved_from = self._resolve_version(project_id, from_version, request_id=rid)
        resolved_to = self._resolve_version(project_id, to_version, request_id=rid)

        from_path = self.artifact_path(project_id, resolved_from, "presentation_ir", request_id=rid)
        to_path = self.artifact_path(project_id, resolved_to, "presentation_ir", request_id=rid)
        from_ir = json.loads(from_path.read_text(encoding="utf-8"))
        to_ir = json.loads(to_path.read_text(encoding="utf-8"))

        return {
            "request_id": rid,
            "project_id": project_id,
            "from_version": resolved_from,
            "to_version": resolved_to,
            "diff": diff_presentations(from_ir, to_ir),
        }

    def get_download_link(
        self,
        project_id: str,
        version: str,
        artifact: str,
        *,
        ttl_seconds: int = DEFAULT_DOWNLOAD_TTL_SECONDS,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Issue a short-lived HMAC-signed download URL for a rendered artifact (ENH-06 remote)."""
        rid = request_id or new_request_id()
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int):
            raise ServiceError(
                "invalid-ttl",
                f"ttl_seconds must be an integer between {MIN_DOWNLOAD_TTL_SECONDS} and {MAX_DOWNLOAD_TTL_SECONDS}.",
                suggestion=f"Use a value between {MIN_DOWNLOAD_TTL_SECONDS} and {MAX_DOWNLOAD_TTL_SECONDS} (default {DEFAULT_DOWNLOAD_TTL_SECONDS}).",
                request_id=rid,
            )
        if ttl_seconds < MIN_DOWNLOAD_TTL_SECONDS or ttl_seconds > MAX_DOWNLOAD_TTL_SECONDS:
            raise ServiceError(
                "invalid-ttl",
                f"ttl_seconds ({ttl_seconds}) must be between {MIN_DOWNLOAD_TTL_SECONDS} and {MAX_DOWNLOAD_TTL_SECONDS}.",
                suggestion=f"Use a value between {MIN_DOWNLOAD_TTL_SECONDS} and {MAX_DOWNLOAD_TTL_SECONDS} (default {DEFAULT_DOWNLOAD_TTL_SECONDS}).",
                request_id=rid,
            )

        path = self.artifact_path(project_id, version, artifact, request_id=rid)
        resolved_version = path.parents[1].name

        rate_key = self._user_key()
        allowed, retry_after = self.download_manager.check_rate_limit(rate_key)
        if not allowed:
            log_event(
                level="WARNING",
                event="download_link_rate_limited",
                request_id=rid,
                tool="get_download_link",
                outcome="error",
                error_code="rate-limited",
                tenant_hash=self.tenant_hash,
            )
            raise ServiceError(
                "rate-limited",
                "Download link rate limit exceeded for this user.",
                suggestion=f"Wait {retry_after} seconds before requesting another download link.",
                request_id=rid,
                retry_after_seconds=retry_after,
            )

        issued = self.download_manager.issue_token(
            project_id=project_id,
            version=resolved_version,
            artifact=artifact,
            tenant_key=self.tenant_key,
            ttl_seconds=ttl_seconds,
        )
        METRICS.record_download_link_issued()
        log_event(
            level="INFO",
            event="download_link_issued",
            request_id=rid,
            tool="get_download_link",
            outcome="ok",
            tenant_hash=self.tenant_hash,
        )
        media_type = ARTIFACT_MEDIA_TYPES.get(artifact) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return {
            "request_id": rid,
            "project_id": project_id,
            "version": resolved_version,
            "artifact": artifact,
            "filename": path.name,
            "media_type": media_type,
            "download_url": issued["download_url"],
            "token": issued["token"],
            "expires_at": issued["expires_at"],
            "ttl_seconds": issued["ttl_seconds"],
        }

    def delete_version(
        self,
        project_id: str,
        version: str,
        *,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        rid = request_id or new_request_id()
        project_id = self._validate_project_id(project_id, request_id=rid)
        version = self._validate_version(version, request_id=rid)

        acquired = self._write_lock.acquire(timeout=self.lock_timeout_seconds)
        if not acquired:
            raise ServiceError(
                "service-busy",
                "Another write operation is currently in progress.",
                suggestion="Wait a few seconds and retry the request.",
                request_id=rid,
                retry_after_seconds=5,
            )
        try:
            record = self._read_record(project_id, request_id=rid)
            deleted = self.artifact_store.delete_version(project_id, version)
            if not deleted:
                raise ServiceNotFoundError(
                    "version-not-found",
                    f"Version not found: {project_id}/{version}",
                    suggestion="Check available versions with list_versions.",
                    request_id=rid,
                )

            remaining = self.artifact_store.list_versions(project_id)
            new_current = remaining[0] if remaining else None

            record["current_version"] = new_current
            record["version_number"] = int(new_current[1:]) if new_current else 0
            record["updated_at"] = _utc_now()
            self.metadata_store.write_project(project_id, record)
            METRICS.record_delete()

            log_event(
                level="INFO",
                event="delete_version",
                request_id=rid,
                tool="delete_version",
                outcome="ok",
                tenant_hash=self.tenant_hash,
            )
            return {
                "request_id": rid,
                "deleted": True,
                "project_id": project_id,
                "version": version,
                "current_version": new_current,
                "remaining_versions": remaining,
            }
        finally:
            self._write_lock.release()

    def delete_project(self, project_id: str, *, request_id: str | None = None) -> dict[str, Any]:
        rid = request_id or new_request_id()
        project_id = self._validate_project_id(project_id, request_id=rid)

        acquired = self._write_lock.acquire(timeout=self.lock_timeout_seconds)
        if not acquired:
            raise ServiceError(
                "service-busy",
                "Another write operation is currently in progress.",
                suggestion="Wait a few seconds and retry the request.",
                request_id=rid,
                retry_after_seconds=5,
            )
        try:
            self._read_record(project_id, request_id=rid)
            deleted = self.artifact_store.delete_project(project_id)
            if not deleted:
                raise ServiceNotFoundError(
                    "project-not-found",
                    f"Project not found: {project_id}",
                    suggestion="Verify the project_id using list_projects.",
                    request_id=rid,
                )
            self.metadata_store.delete_project_record(project_id)
            METRICS.record_delete()

            log_event(
                level="INFO",
                event="delete_project",
                request_id=rid,
                tool="delete_project",
                outcome="ok",
                tenant_hash=self.tenant_hash,
            )
            return {
                "request_id": rid,
                "deleted": True,
                "project_id": project_id,
            }
        finally:
            self._write_lock.release()

    def get_presentation_ir(self, project_id: str, version: str = "latest") -> dict[str, Any]:
        path = self.artifact_path(project_id, version, "presentation_ir")
        return json.loads(path.read_text(encoding="utf-8"))

    def get_artifact(
        self,
        project_id: str,
        version: str,
        artifact: str,
        *,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        rid = request_id or new_request_id()
        path = self.artifact_path(project_id, version, artifact, request_id=rid)
        resolved_version = path.parents[1].name
        cached_index = self.artifact_store.read_artifact_index(project_id, resolved_version)
        entry = cached_index.get(artifact) if cached_index else None
        cached_sha = entry.get("sha256") if entry else None
        cached_size = entry.get("size_bytes") if entry else None
        if cached_sha is None:
            manifest = self.artifact_store.read_manifest(project_id, resolved_version)
            if manifest:
                cached_sha = manifest.get("files", {}).get(path.name)
        details = self._artifact_details(
            project_id,
            resolved_version,
            artifact,
            path,
            cached_sha256=cached_sha,
            cached_size_bytes=cached_size,
        )
        details["request_id"] = rid
        return details

    def read_artifact(self, project_id: str, version: str, artifact: str) -> str | bytes:
        path = self.artifact_path(project_id, version, artifact)
        if path.suffix.lower() in {".json", ".py"}:
            return path.read_text(encoding="utf-8")
        return path.read_bytes()

    def read_schema(self) -> str:
        return bundled_asset("schemas", "presentation.schema.json").read_text(encoding="utf-8")

    def read_example(self, name: str) -> str:
        if not EXAMPLE_NAME_PATTERN.fullmatch(name):
            raise ServiceError(
                "invalid-identifier",
                "Example name may contain only letters, digits, underscores, and hyphens",
            )
        return bundled_asset("examples", f"{name}.json").read_text(encoding="utf-8")

    def artifact_path(
        self,
        project_id: str,
        version: str,
        artifact: str,
        *,
        request_id: str | None = None,
    ) -> Path:
        project_id = self._validate_project_id(project_id, request_id=request_id)
        resolved_version = self._resolve_version(project_id, version, request_id=request_id)
        if artifact not in ARTIFACT_FILES:
            raise ServiceError(
                "invalid-identifier",
                f"Unknown artifact '{artifact}'. Choose one of: {', '.join(ARTIFACT_FILES)}",
                request_id=request_id,
            )
        try:
            return self.artifact_store.artifact_path(project_id, resolved_version, ARTIFACT_FILES[artifact])
        except FileNotFoundError as exc:
            raise ServiceNotFoundError(
                "artifact-not-found",
                f"Artifact not found: {project_id}/{resolved_version}/{artifact}",
                suggestion="Verify the version and artifact name with get_project.",
                request_id=request_id,
            ) from exc

    def _build_artifact_index(self, output_dir: Path, manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Build per-version artifact metadata cache reusing hashes already in manifest.json."""
        manifest_files = manifest.get("files", {}) if isinstance(manifest, dict) else {}
        index: dict[str, dict[str, Any]] = {}
        for artifact, filename in ARTIFACT_FILES.items():
            path = output_dir / filename
            if not path.is_file():
                continue
            sha = manifest_files.get(filename) or _sha256(path)
            index[artifact] = {
                "filename": filename,
                "size_bytes": path.stat().st_size,
                "sha256": sha,
            }
        return index

    def _artifact_catalog(
        self,
        project_id: str,
        version: str,
        *,
        manifest: dict[str, Any] | None = None,
        artifact_index: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        cached_index = (
            artifact_index
            if artifact_index is not None
            else self.artifact_store.read_artifact_index(project_id, version)
        )
        output_dir = self.projects_dir / project_id / "versions" / version / "output"
        result: dict[str, Any] = {}

        if cached_index is not None:
            for artifact in ARTIFACT_FILES:
                entry = cached_index.get(artifact)
                if not entry:
                    continue
                path = output_dir / entry["filename"]
                result[artifact] = self._artifact_details(
                    project_id,
                    version,
                    artifact,
                    path,
                    cached_sha256=entry.get("sha256"),
                    cached_size_bytes=entry.get("size_bytes"),
                )
            return result

        manifest_data = manifest if manifest is not None else self.artifact_store.read_manifest(project_id, version)
        manifest_files = manifest_data.get("files", {}) if isinstance(manifest_data, dict) else {}
        for artifact, filename in ARTIFACT_FILES.items():
            path = (output_dir / filename).resolve()
            if not path.is_relative_to(self.projects_dir) or not path.is_file():
                continue
            result[artifact] = self._artifact_details(
                project_id,
                version,
                artifact,
                path,
                cached_sha256=manifest_files.get(filename),
            )
        return result

    def _artifact_details(
        self,
        project_id: str,
        version: str,
        artifact: str,
        path: Path,
        *,
        cached_sha256: str | None = None,
        cached_size_bytes: int | None = None,
    ) -> dict[str, Any]:
        media_type = ARTIFACT_MEDIA_TYPES.get(artifact) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        size_bytes = cached_size_bytes if cached_size_bytes is not None else path.stat().st_size
        sha256_value = cached_sha256 if cached_sha256 is not None else _sha256(path)
        result: dict[str, Any] = {
            "artifact": artifact,
            "filename": path.name,
            "media_type": media_type,
            "size_bytes": size_bytes,
            "sha256": sha256_value,
            "resource_uri": f"lectureforge://projects/{project_id}/versions/{version}/artifacts/{artifact}",
        }
        if self.expose_local_paths:
            try:
                relative_posix = path.resolve().relative_to(self.data_dir).as_posix()
            except ValueError:
                relative_posix = f"projects/{project_id}/versions/{version}/output/{path.name}"
            host_root = self._resolve_host_data_dir()
            if host_root:
                host_path, file_uri = _map_host_path(host_root, relative_posix)
                result["host_path"] = host_path
                result["relative_path"] = relative_posix
                result["path"] = host_path
                if file_uri:
                    result["file_uri"] = file_uri
            else:
                result["relative_path"] = relative_posix
                result["hint"] = MOUNT_HINT
        return result

    def _resolve_version(self, project_id: str, version: str, *, request_id: str | None = None) -> str:
        if version == "latest":
            record = self._read_record(project_id, request_id=request_id)
            version = str(record.get("current_version", "") or "")
            if not version:
                raise ServiceNotFoundError(
                    "version-not-found",
                    f"Project has no rendered versions: {project_id}",
                    suggestion="Render a new version for this project.",
                    request_id=request_id,
                )
        return self._validate_version(version, request_id=request_id)

    @staticmethod
    def _validate_project_id(project_id: str, *, request_id: str | None = None) -> str:
        if not PROJECT_ID_PATTERN.fullmatch(str(project_id)):
            raise ServiceError(
                "invalid-identifier",
                "project_id must match proj_ followed by 24 lowercase hexadecimal characters",
                request_id=request_id,
            )
        return str(project_id)

    @staticmethod
    def _validate_version(version: str, *, request_id: str | None = None) -> str:
        if not VERSION_PATTERN.fullmatch(str(version)):
            raise ServiceError(
                "invalid-identifier",
                "version must be 'latest' or match v followed by a positive integer",
                request_id=request_id,
            )
        return str(version)

    def _read_record(self, project_id: str, *, request_id: str | None = None) -> dict[str, Any]:
        record = self.metadata_store.read_project(project_id)
        if record is None:
            raise ServiceNotFoundError(
                "project-not-found",
                f"Project not found: {project_id}",
                suggestion="Verify the project_id using list_projects.",
                request_id=request_id,
            )
        return record

    @staticmethod
    def _count_versions(versions_dir: Path) -> int:
        if not versions_dir.exists():
            return 0
        return sum(1 for path in versions_dir.iterdir() if VERSION_PATTERN.fullmatch(path.name))

    @staticmethod
    def _next_version_number(versions_dir: Path) -> int:
        if not versions_dir.exists():
            return 1
        existing = [int(match.group(1)) for path in versions_dir.iterdir() if (match := VERSION_PATTERN.fullmatch(path.name))]
        return max(existing, default=0) + 1


__all__ = [
    "ARTIFACT_FILES",
    "ARTIFACT_MEDIA_TYPES",
    "MOUNT_HINT",
    "PresentationService",
    "ServiceError",
    "ServiceNotFoundError",
    "bundled_asset",
]
