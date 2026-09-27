from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import shutil
import sysconfig
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .export import compile_project
from .models import PresentationSpec
from .validation import validate_content


PROJECT_ID_PATTERN = re.compile(r"^proj_[a-f0-9]{24}$")
VERSION_PATTERN = re.compile(r"^v([1-9][0-9]*)$")
EXAMPLE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")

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


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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

    def __init__(self, data_dir: str | Path | None = None, *, expose_local_paths: bool = True):
        configured = data_dir or os.environ.get("LECTUREFORGE_DATA_DIR")
        if configured is None:
            configured = Path(__file__).resolve().parents[2] / "local-data" / "mcp"
        self.data_dir = Path(configured).expanduser().resolve()
        self.projects_dir = self.data_dir / "projects"
        self.expose_local_paths = expose_local_paths
        self._write_lock = threading.RLock()

    def validate(self, deck: dict[str, Any], *, include_canonical: bool = False) -> dict[str, Any]:
        try:
            spec = PresentationSpec.from_dict(deck)
            issues = [item.to_dict() for item in validate_content(spec)]
            errors = [item for item in issues if item["severity"] == "error"]
            result: dict[str, Any] = {
                "valid": not errors,
                "title": spec.title,
                "audience": spec.audience,
                "slide_count": len(spec.slides),
                "slide_types": [slide.type for slide in spec.slides],
                "issues": issues,
                "errors": errors,
            }
            if include_canonical:
                result["canonical_ir"] = spec.to_dict()
            return result
        except (TypeError, ValueError) as exc:
            return {
                "valid": False,
                "issues": [],
                "errors": [{"severity": "error", "code": "invalid-ir", "message": str(exc), "slide_id": None}],
            }

    def render(
        self,
        deck: dict[str, Any],
        *,
        project_id: str | None = None,
        expected_base_version: str | None = None,
    ) -> dict[str, Any]:
        spec = PresentationSpec.from_dict(deck)
        content_errors = [item for item in validate_content(spec) if item.severity == "error"]
        if content_errors:
            raise ValueError("Presentation IR has validation errors: " + "; ".join(item.message for item in content_errors))

        with self._write_lock:
            record: dict[str, Any] | None = None
            if project_id is None:
                project_id = "proj_" + uuid.uuid4().hex[:24]
            else:
                project_id = self._validate_project_id(project_id)
                record = self._read_record(project_id)

            if expected_base_version is not None:
                if record is None:
                    raise ValueError("expected_base_version can only be used with an existing project")
                expected_base_version = self._validate_version(expected_base_version)
                actual = str(record.get("current_version", ""))
                if actual != expected_base_version:
                    raise ValueError(
                        f"Stale revision: expected base {expected_base_version}, but the current version is {actual or 'missing'}"
                    )

            project_dir = self.projects_dir / project_id
            versions_dir = project_dir / "versions"
            version_number = self._next_version_number(versions_dir)
            version = f"v{version_number}"
            final_version_dir = versions_dir / version
            staging_dir = versions_dir / f".staging-{version}-{uuid.uuid4().hex}"
            output_dir = staging_dir / "output"

            try:
                manifest = compile_project(spec, output_dir)
                final_version_dir.parent.mkdir(parents=True, exist_ok=True)
                if final_version_dir.exists():
                    raise RuntimeError(f"Version already exists: {version}")
                staging_dir.replace(final_version_dir)
            except Exception:
                if staging_dir.exists():
                    shutil.rmtree(staging_dir, ignore_errors=True)
                raise

            now = _utc_now()
            if record is None:
                record = {"project_id": project_id, "created_at": now}
            record.update(
                title=spec.title,
                audience=spec.audience,
                slide_count=len(spec.slides),
                status="COMPLETED",
                current_version=version,
                version_number=version_number,
                updated_at=now,
            )
            self._write_record(project_id, record)

            return {
                "status": "COMPLETED",
                "project_id": project_id,
                "version": version,
                "title": spec.title,
                "slide_count": len(spec.slides),
                "manifest": manifest,
                "artifacts": self._artifact_catalog(project_id, version),
            }

    def list_projects(self) -> dict[str, Any]:
        if not self.projects_dir.exists():
            return {"projects": []}
        projects: list[dict[str, Any]] = []
        for record_path in self.projects_dir.glob("proj_*/project.json"):
            try:
                record = json.loads(record_path.read_text(encoding="utf-8"))
                if PROJECT_ID_PATTERN.fullmatch(str(record.get("project_id", ""))):
                    projects.append(record)
            except (OSError, json.JSONDecodeError):
                continue
        projects.sort(key=lambda item: str(item.get("updated_at", "")), reverse=True)
        return {"projects": projects}

    def get_project(self, project_id: str) -> dict[str, Any]:
        project_id = self._validate_project_id(project_id)
        record = self._read_record(project_id)
        current_version = record.get("current_version")
        return {
            **record,
            "versions": self.list_versions(project_id)["versions"],
            "current_artifacts": self._artifact_catalog(project_id, current_version) if current_version else {},
        }

    def list_versions(self, project_id: str) -> dict[str, Any]:
        project_id = self._validate_project_id(project_id)
        self._read_record(project_id)
        versions_dir = self.projects_dir / project_id / "versions"
        versions: list[dict[str, Any]] = []
        if versions_dir.exists():
            version_dirs = sorted(
                (path for path in versions_dir.iterdir() if VERSION_PATTERN.fullmatch(path.name)),
                key=lambda path: int(path.name[1:]),
                reverse=True,
            )
            for version_dir in version_dirs:
                manifest_path = version_dir / "output" / "manifest.json"
                if not manifest_path.is_file():
                    continue
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                versions.append(
                    {
                        "version": version_dir.name,
                        "status": manifest.get("status"),
                        "generated_at": manifest.get("generated_at"),
                        "title": manifest.get("title"),
                        "slide_count": manifest.get("slide_count"),
                        "artifacts": self._artifact_catalog(project_id, version_dir.name),
                    }
                )
        return {"project_id": project_id, "versions": versions}

    def get_presentation_ir(self, project_id: str, version: str = "latest") -> dict[str, Any]:
        path = self.artifact_path(project_id, version, "presentation_ir")
        return json.loads(path.read_text(encoding="utf-8"))

    def get_artifact(self, project_id: str, version: str, artifact: str) -> dict[str, Any]:
        path = self.artifact_path(project_id, version, artifact)
        resolved_version = path.parents[1].name
        return self._artifact_details(project_id, resolved_version, artifact, path)

    def read_artifact(self, project_id: str, version: str, artifact: str) -> str | bytes:
        path = self.artifact_path(project_id, version, artifact)
        if path.suffix.lower() in {".json", ".py"}:
            return path.read_text(encoding="utf-8")
        return path.read_bytes()

    def read_schema(self) -> str:
        return bundled_asset("schemas", "presentation.schema.json").read_text(encoding="utf-8")

    def read_example(self, name: str) -> str:
        if not EXAMPLE_NAME_PATTERN.fullmatch(name):
            raise ValueError("Example name may contain only letters, digits, underscores, and hyphens")
        return bundled_asset("examples", f"{name}.json").read_text(encoding="utf-8")

    def artifact_path(self, project_id: str, version: str, artifact: str) -> Path:
        project_id = self._validate_project_id(project_id)
        resolved_version = self._resolve_version(project_id, version)
        if artifact not in ARTIFACT_FILES:
            raise ValueError(f"Unknown artifact '{artifact}'. Choose one of: {', '.join(ARTIFACT_FILES)}")
        output_dir = self.projects_dir / project_id / "versions" / resolved_version / "output"
        path = (output_dir / ARTIFACT_FILES[artifact]).resolve()
        if not path.is_relative_to(self.projects_dir) or not path.is_file():
            raise FileNotFoundError(f"Artifact not found: {project_id}/{resolved_version}/{artifact}")
        return path

    def _artifact_catalog(self, project_id: str, version: str) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for artifact in ARTIFACT_FILES:
            try:
                result[artifact] = self.get_artifact(project_id, version, artifact)
            except FileNotFoundError:
                continue
        return result

    def _artifact_details(self, project_id: str, version: str, artifact: str, path: Path) -> dict[str, Any]:
        media_type = ARTIFACT_MEDIA_TYPES.get(artifact) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        result = {
            "artifact": artifact,
            "filename": path.name,
            "media_type": media_type,
            "size_bytes": path.stat().st_size,
            "sha256": _sha256(path),
            "resource_uri": f"lectureforge://projects/{project_id}/versions/{version}/artifacts/{artifact}",
        }
        if self.expose_local_paths:
            result.update(file_uri=path.as_uri(), path=str(path))
        return result

    def _resolve_version(self, project_id: str, version: str) -> str:
        if version == "latest":
            record = self._read_record(project_id)
            version = str(record.get("current_version", ""))
            if not version:
                raise FileNotFoundError(f"Project has no rendered versions: {project_id}")
        return self._validate_version(version)

    @staticmethod
    def _validate_project_id(project_id: str) -> str:
        if not PROJECT_ID_PATTERN.fullmatch(str(project_id)):
            raise ValueError("project_id must match proj_ followed by 24 lowercase hexadecimal characters")
        return str(project_id)

    @staticmethod
    def _validate_version(version: str) -> str:
        if not VERSION_PATTERN.fullmatch(str(version)):
            raise ValueError("version must be 'latest' or match v followed by a positive integer")
        return str(version)

    def _read_record(self, project_id: str) -> dict[str, Any]:
        path = self.projects_dir / project_id / "project.json"
        if not path.is_file():
            raise FileNotFoundError(f"Project not found: {project_id}")
        return json.loads(path.read_text(encoding="utf-8"))

    def _write_record(self, project_id: str, record: dict[str, Any]) -> None:
        path = self.projects_dir / project_id / "project.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        temporary.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)

    @staticmethod
    def _next_version_number(versions_dir: Path) -> int:
        if not versions_dir.exists():
            return 1
        existing = [int(match.group(1)) for path in versions_dir.iterdir() if (match := VERSION_PATTERN.fullmatch(path.name))]
        return max(existing, default=0) + 1


__all__ = ["ARTIFACT_FILES", "PresentationService", "bundled_asset"]
