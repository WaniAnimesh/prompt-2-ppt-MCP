from __future__ import annotations

import argparse
from collections import OrderedDict
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable

from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

import compiler
from . import limits as contract_limits
from .jobs import JobManager
from .logging_utils import log_event, new_request_id, short_tenant_hash
from .mcp_service import ARTIFACT_MEDIA_TYPES, PresentationService, ServiceError, ServiceNotFoundError
from .metrics import METRICS
from .remote_auth import JwtTokenVerifier, RemoteAuthConfig
from .storage import DEFAULT_DOWNLOAD_TTL_SECONDS, SignedDownloadManager


SERVER_INSTRUCTIONS = """
LectureForge converts complete, validated Presentation IR into editable PowerPoint files.
The connected model owns research, factual accuracy, citations, and narrative planning.
LectureForge owns the schema, structural validation, deterministic rendering, immutable
versions, slide-level revisions, visual previews, and artifact delivery. Read the presentation
schema, limits, and an example before authoring a deck. Validate IR before rendering it. To
revise a deck, prefer revise_slides with targeted slide operations keyed by slide_id and
expected_base_version set; use full-IR render_presentation only for complete rewrites.
""".strip()


def _max_tenant_services() -> int:
    raw = os.environ.get("LECTUREFORGE_MAX_TENANT_SERVICES", "").strip()
    if not raw:
        return contract_limits.MAX_TENANT_SERVICES
    try:
        return max(1, int(raw))
    except ValueError:
        return contract_limits.MAX_TENANT_SERVICES


_remote_auth = RemoteAuthConfig.from_env()
mcp = MCPServer(
    name="LectureForge",
    instructions=SERVER_INSTRUCTIONS,
    token_verifier=JwtTokenVerifier(_remote_auth) if _remote_auth else None,
    auth=_remote_auth.auth_settings() if _remote_auth else None,
)
_download_manager = SignedDownloadManager()
_job_manager = JobManager()
_service = PresentationService(
    expose_local_paths=_remote_auth is None,
    download_manager=_download_manager,
    job_manager=_job_manager,
)
_tenant_services: OrderedDict[str, PresentationService] = OrderedDict()
_tenant_services_lock = threading.Lock()


def configure_service(
    data_dir: str | Path | None = None,
    *,
    download_manager: SignedDownloadManager | None = None,
    job_manager: JobManager | None = None,
) -> PresentationService:
    """Configure the application-owned data directory before the server starts."""
    global _service, _tenant_services, _download_manager, _job_manager
    _download_manager = download_manager if download_manager is not None else SignedDownloadManager()
    _job_manager = job_manager if job_manager is not None else JobManager()
    _service = PresentationService(
        data_dir,
        expose_local_paths=_remote_auth is None,
        download_manager=_download_manager,
        job_manager=_job_manager,
    )
    with _tenant_services_lock:
        _tenant_services = OrderedDict()
    return _service


def get_download_manager() -> SignedDownloadManager:
    """Return the active SignedDownloadManager shared by tools and /download/{token}."""
    return _download_manager


def get_job_manager() -> JobManager:
    """Return the active JobManager shared by async tools and get_job_status."""
    return _job_manager


def _request_service_and_tenant() -> tuple[PresentationService, str | None]:
    """Return local storage for stdio, or an issuer/subject-isolated remote tenant (LRU cached)."""
    token = get_access_token()
    if token is None:
        return _service, None

    subject = (token.subject or token.client_id).strip()
    issuer = str((token.claims or {}).get("iss", "")).strip()
    if not subject or not issuer:
        raise PermissionError("The access token does not identify a stable issuer and subject")
    tenant_key = hashlib.sha256(f"{issuer}\0{subject}".encode("utf-8")).hexdigest()[:32]
    max_size = _max_tenant_services()
    with _tenant_services_lock:
        service = _tenant_services.get(tenant_key)
        if service is not None:
            _tenant_services.move_to_end(tenant_key)
            return service, short_tenant_hash(tenant_key)
        service = PresentationService(
            _service.data_dir / "tenants" / tenant_key,
            expose_local_paths=False,
            tenant_hash=short_tenant_hash(tenant_key),
            tenant_key=tenant_key,
            download_manager=_download_manager,
            job_manager=_job_manager,
        )
        _tenant_services[tenant_key] = service
        while len(_tenant_services) > max_size:
            _tenant_services.popitem(last=False)
        return service, short_tenant_hash(tenant_key)


def _request_service() -> PresentationService:
    """Return the active PresentationService for the current request."""
    service, _ = _request_service_and_tenant()
    return service


def _error_code_for_exception(exc: Exception) -> str:
    if isinstance(exc, (ServiceError, ServiceNotFoundError)):
        return exc.code
    if isinstance(exc, PermissionError):
        return "auth-error"
    if isinstance(exc, FileNotFoundError):
        return "artifact-not-found"
    if isinstance(exc, ValueError):
        return "invalid-identifier"
    return "internal-error"


def _execute_tool(
    tool_name: str,
    handler: Callable[[PresentationService, str], dict[str, Any]],
    *,
    attach_request_id: bool = True,
) -> dict[str, Any]:
    """Run a tool handler with request_id generation, metrics, and structured stderr logging."""
    request_id = new_request_id()
    started = time.perf_counter()
    tenant_hash: str | None = None
    try:
        service, tenant_hash = _request_service_and_tenant()
        result = handler(service, request_id)
        if attach_request_id and isinstance(result, dict):
            result.setdefault("request_id", request_id)
        duration_ms = (time.perf_counter() - started) * 1000.0
        outcome = "ok"
        error_code: str | None = None
        if isinstance(result, dict) and result.get("valid") is False:
            outcome = "validation_failed"
            errors = result.get("errors")
            if isinstance(errors, list) and errors and isinstance(errors[0], dict):
                error_code = str(errors[0].get("code", "invalid-ir"))
            else:
                error_code = "invalid-ir"
        METRICS.record_tool_call(tool_name, duration_ms=duration_ms, outcome=outcome, error_code=error_code)
        log_event(
            level="INFO",
            event="tool_call",
            request_id=request_id,
            tool=tool_name,
            duration_ms=duration_ms,
            outcome=outcome,
            error_code=error_code,
            tenant_hash=tenant_hash,
        )
        return result
    except Exception as exc:
        duration_ms = (time.perf_counter() - started) * 1000.0
        code = _error_code_for_exception(exc)
        METRICS.record_tool_call(tool_name, duration_ms=duration_ms, outcome="error", error_code=code)
        log_event(
            level="ERROR",
            event="tool_call",
            request_id=request_id,
            tool=tool_name,
            duration_ms=duration_ms,
            outcome="error",
            error_code=code,
            tenant_hash=tenant_hash,
        )
        if isinstance(exc, (ServiceError, ServiceNotFoundError)):
            if exc.request_id is None:
                error = ServiceError(
                    code,
                    exc.message,
                    suggestion=exc.suggestion,
                    request_id=request_id,
                    retry_after_seconds=getattr(exc, "retry_after_seconds", None),
                    details=getattr(exc, "details", None),
                )
                raise ToolError(str(error)) from exc
            raise ToolError(str(exc)) from exc
        error = ServiceError(
            code,
            str(exc),
            request_id=request_id,
        )
        raise ToolError(str(error)) from exc


@mcp.tool()
def validate_presentation(presentation: dict[str, Any], include_canonical: bool = False) -> dict[str, Any]:
    """Validate complete Presentation IR without writing files.

    Call this before render_presentation. Set include_canonical when the model needs
    LectureForge's normalized form with default theme fields filled in.
    """
    return _execute_tool(
        "validate_presentation",
        lambda service, rid: service.validate(presentation, include_canonical=include_canonical, request_id=rid),
    )


@mcp.tool()
def render_presentation(
    presentation: dict[str, Any],
    project_id: str | None = None,
    expected_base_version: str | None = None,
    renderer_profile: str | None = None,
    async_mode: bool = False,
) -> dict[str, Any]:
    """Render complete Presentation IR into an editable PPTX and source bundle.

    Omit project_id for a new project. For a revision, pass the existing project_id
    and its current version as expected_base_version. Set async_mode=True to run in
    the background and poll with get_job_status.
    """
    return _execute_tool(
        "render_presentation",
        lambda service, rid: service.render(
            presentation,
            project_id=project_id,
            expected_base_version=expected_base_version,
            renderer_profile=renderer_profile,
            async_mode=async_mode,
            request_id=rid,
        ),
    )


@mcp.tool()
def revise_slides(
    project_id: str,
    expected_base_version: str,
    operations: list[dict[str, Any]],
    dry_run: bool = False,
    renderer_profile: str | None = None,
) -> dict[str, Any]:
    """Apply targeted slide operations (insert_after, replace, delete, move, set_theme) by slide_id.

    Preserves untouched slides with identical hashes and checks expected_base_version.
    Set dry_run=True to validate and preview the diff without writing a new version.
    """
    return _execute_tool(
        "revise_slides",
        lambda service, rid: service.revise_slides(
            project_id,
            expected_base_version,
            operations,
            dry_run=dry_run,
            renderer_profile=renderer_profile,
            request_id=rid,
        ),
    )


@mcp.tool()
def preview_presentation(
    project_id: str,
    version: str = "latest",
    slides: list[int] | None = None,
    contact_sheet: bool = False,
    async_mode: bool = False,
) -> dict[str, Any]:
    """Render advisory PNG slide previews cached by version hash (with font-replacement reporting)."""
    return _execute_tool(
        "preview_presentation",
        lambda service, rid: service.preview_presentation(
            project_id,
            version,
            slides=slides,
            contact_sheet=contact_sheet,
            async_mode=async_mode,
            request_id=rid,
        ),
    )


@mcp.tool()
def get_job_status(job_id: str) -> dict[str, Any]:
    """Check status and result of an asynchronous render_presentation or preview_presentation job."""
    return _execute_tool("get_job_status", lambda service, rid: service.get_job_status(job_id, request_id=rid))


@mcp.tool()
def list_projects() -> dict[str, Any]:
    """List locally rendered presentation projects, most recently updated first."""
    return _execute_tool("list_projects", lambda service, rid: service.list_projects(request_id=rid))


@mcp.tool()
def get_project(project_id: str) -> dict[str, Any]:
    """Get one project's current state, immutable versions, and artifact references."""
    return _execute_tool("get_project", lambda service, rid: service.get_project(project_id, request_id=rid))


@mcp.tool()
def list_versions(project_id: str) -> dict[str, Any]:
    """List all successfully rendered versions of a presentation project."""
    return _execute_tool("list_versions", lambda service, rid: service.list_versions(project_id, request_id=rid))


@mcp.tool()
def diff_versions(project_id: str, from_version: str, to_version: str = "latest") -> dict[str, Any]:
    """Compare two rendered versions of a project by slide_id and changed fields."""
    return _execute_tool(
        "diff_versions",
        lambda service, rid: service.diff_versions(project_id, from_version, to_version, request_id=rid),
    )


@mcp.tool()
def get_presentation_ir(project_id: str, version: str = "latest") -> dict[str, Any]:
    """Read the canonical Presentation IR for a project version or the latest version."""
    return _execute_tool(
        "get_presentation_ir",
        lambda service, _rid: service.get_presentation_ir(project_id, version),
        attach_request_id=False,
    )


@mcp.tool()
def get_artifact(project_id: str, artifact: str, version: str = "latest") -> dict[str, Any]:
    """Get safe metadata and resource/file URIs for one generated artifact.

    Artifact choices are powerpoint, source_bundle, presentation_ir, manifest,
    validation, and python_source.
    """
    return _execute_tool(
        "get_artifact",
        lambda service, rid: service.get_artifact(project_id, version, artifact, request_id=rid),
    )


@mcp.tool()
def get_download_link(
    project_id: str,
    version: str,
    artifact: str,
    ttl_seconds: int = DEFAULT_DOWNLOAD_TTL_SECONDS,
) -> dict[str, Any]:
    """Generate a short-lived signed download URL for an artifact (default 600s, max 3600s)."""
    return _execute_tool(
        "get_download_link",
        lambda service, rid: service.get_download_link(
            project_id,
            version,
            artifact,
            ttl_seconds=ttl_seconds,
            request_id=rid,
        ),
    )


@mcp.tool()
def delete_version(project_id: str, version: str) -> dict[str, Any]:
    """Delete a specific rendered version of a project and update project metadata."""
    return _execute_tool(
        "delete_version",
        lambda service, rid: service.delete_version(project_id, version, request_id=rid),
    )


@mcp.tool()
def delete_project(project_id: str) -> dict[str, Any]:
    """Permanently delete a project and all of its rendered versions and artifacts."""
    return _execute_tool(
        "delete_project",
        lambda service, rid: service.delete_project(project_id, request_id=rid),
    )


@mcp.tool()
def get_server_info() -> dict[str, Any]:
    """Return server version, schema version, renderer profile, active limits, metrics, and features."""
    return _execute_tool("get_server_info", lambda service, rid: service.get_server_info(request_id=rid))


@mcp.resource("lectureforge://schema/presentation")
def presentation_schema() -> str:
    """The authoritative JSON Schema for complete Presentation IR."""
    return _request_service().read_schema()


@mcp.resource("lectureforge://limits")
def presentation_limits() -> str:
    """Active deck, slide capacity, text, and service limits."""
    return json.dumps(_request_service().get_limits(), indent=2)


@mcp.resource("lectureforge://examples/{name}")
def presentation_example(name: str) -> str:
    """A complete Presentation IR example. The bundled example is gradient_descent."""
    return _request_service().read_example(name)


@mcp.resource("lectureforge://projects/{project_id}/versions/{version}/artifacts/{artifact}")
def presentation_artifact(project_id: str, version: str, artifact: str) -> str | bytes:
    """Read a generated project artifact by immutable LectureForge resource URI."""
    return _request_service().read_artifact(project_id, version, artifact)


@mcp.custom_route("/health", methods=["GET"], include_in_schema=False)
async def health(_: Request) -> JSONResponse:
    """Unauthenticated liveness endpoint for container orchestrators."""
    return JSONResponse(
        {
            "status": "ok",
            "service": "lectureforge-mcp",
            "version": getattr(compiler, "__version__", "1.0.0"),
        }
    )


@mcp.custom_route("/ready", methods=["GET"], include_in_schema=False)
async def ready(_: Request) -> JSONResponse:
    """Readiness endpoint verifying storage availability."""
    is_ready, payload = _service.check_readiness()
    return JSONResponse(payload, status_code=200 if is_ready else 503)


@mcp.custom_route("/metrics", methods=["GET"], include_in_schema=False)
async def metrics(_: Request) -> JSONResponse:
    """JSON observability metrics endpoint."""
    return JSONResponse(
        {
            "service": "lectureforge-mcp",
            "version": getattr(compiler, "__version__", "1.0.0"),
            "metrics": METRICS.snapshot(),
        }
    )


@mcp.custom_route("/download/{token}", methods=["GET"], include_in_schema=False)
async def download_artifact(request: Request) -> Response:
    """Serve an artifact via a valid short-lived signed download token (no bearer auth required)."""
    request_id = new_request_id()
    token = str(request.path_params.get("token", ""))
    payload, reason = _download_manager.verify_token(token)
    if payload is None:
        METRICS.record_download_rejected()
        if reason == "expired":
            log_event(
                level="WARNING",
                event="download_rejected",
                request_id=request_id,
                outcome="denied",
                error_code="download-expired",
            )
            return JSONResponse(
                {
                    "error": {
                        "code": "download-expired",
                        "message": "Download link has expired.",
                        "request_id": request_id,
                    }
                },
                status_code=410,
            )
        log_event(
            level="WARNING",
            event="download_rejected",
            request_id=request_id,
            outcome="denied",
            error_code="download-invalid",
        )
        return JSONResponse(
            {
                "error": {
                    "code": "download-invalid",
                    "message": "Download link is invalid.",
                    "request_id": request_id,
                }
            },
            status_code=403,
        )

    tenant_key = str(payload.get("t") or "")
    tenant_hash = short_tenant_hash(tenant_key) if tenant_key else None
    if tenant_key:
        target_service = PresentationService(
            _service.data_dir / "tenants" / tenant_key,
            expose_local_paths=False,
            tenant_hash=tenant_hash,
            tenant_key=tenant_key,
            download_manager=_download_manager,
            job_manager=_job_manager,
        )
    else:
        target_service = _service

    try:
        path = target_service.artifact_path(
            str(payload["p"]),
            str(payload["v"]),
            str(payload["a"]),
            request_id=request_id,
        )
    except (ServiceError, ServiceNotFoundError, FileNotFoundError):
        METRICS.record_download_rejected()
        log_event(
            level="WARNING",
            event="download_rejected",
            request_id=request_id,
            outcome="error",
            error_code="artifact-not-found",
            tenant_hash=tenant_hash,
        )
        return JSONResponse(
            {
                "error": {
                    "code": "artifact-not-found",
                    "message": "Requested artifact was not found.",
                    "request_id": request_id,
                }
            },
            status_code=404,
        )

    artifact = str(payload["a"])
    media_type = ARTIFACT_MEDIA_TYPES.get(artifact) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    content = path.read_bytes()
    METRICS.record_download_served()
    log_event(
        level="INFO",
        event="download_served",
        request_id=request_id,
        outcome="ok",
        tenant_hash=tenant_hash,
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{path.name}"',
            "Cache-Control": "no-store",
            "X-Request-Id": request_id,
        },
    )


@mcp.prompt(title="Author a presentation")
def author_presentation(
    topic: str,
    audience: str,
    slide_count: int = 10,
    instructions: str = "",
) -> str:
    """Create a reliable workflow for authoring and rendering a new presentation."""
    requirements = instructions.strip() or "No additional requirements were supplied."
    return f"""
Create a coherent, accurate, visually varied {slide_count}-slide presentation about
"{topic}" for {audience}.

Additional requirements:
{requirements}

Workflow:
1. Read lectureforge://schema/presentation, lectureforge://limits, and
   lectureforge://examples/gradient_descent.
2. Plan one narrative with a clear opening, development, application, and close.
3. Produce complete Presentation IR. Use only supported slide types. Keep slide titles
   concise, avoid dense bullets, attach sources to factual or quantitative claims, and
   mark synthetic chart data clearly in speaker notes.
4. Call validate_presentation. Correct every error before continuing.
5. Call render_presentation without project_id.
6. Optionally call preview_presentation to visually inspect the rendered slides.
7. Return the project id, version, PowerPoint artifact reference, and any warnings.
""".strip()


@mcp.prompt(title="Revise a presentation")
def revise_presentation(project_id: str, instructions: str, version: str = "latest") -> str:
    """Create a safe immutable workflow for revising an existing presentation."""
    return f"""
Revise LectureForge project {project_id}, starting from version {version}.

Requested changes:
{instructions.strip()}

Workflow:
1. Call get_project and confirm the current version.
2. Call get_presentation_ir for the requested version to inspect slide IDs and content.
3. Prefer revise_slides with targeted slide operations (insert_after, replace, delete,
   move, set_theme) keyed by slide_id and expected_base_version set to the current
   version. Use dry_run=True first if you want to inspect the diff before committing.
   Only fall back to full-IR validate_presentation + render_presentation for a complete
   deck rewrite.
4. Confirm untouched_slides_preserved is true and inspect the returned diff.
5. Return the new version, diff summary, PowerPoint artifact reference, and any warnings.
""".strip()


def run_server(
    *,
    transport: str = "stdio",
    host: str = "127.0.0.1",
    port: int = 8000,
    data_dir: str | Path | None = None,
) -> None:
    configure_service(data_dir)
    if transport == "stdio":
        mcp.run(transport="stdio")
        return
    if transport != "streamable-http":
        raise ValueError("transport must be 'stdio' or 'streamable-http'")
    if host not in {"127.0.0.1", "localhost", "::1"} and _remote_auth is None:
        raise ValueError(
            "Non-loopback HTTP requires LectureForge remote OAuth/JWT configuration. "
            "Set LECTUREFORGE_PUBLIC_URL, LECTUREFORGE_AUTH_ISSUER, "
            "LECTUREFORGE_AUTH_JWKS_URL, and LECTUREFORGE_AUTH_AUDIENCE."
        )
    mcp.run(
        transport="streamable-http",
        host=host,
        port=port,
        stateless_http=True,
        json_response=True,
        max_request_body_size=5 * 1024 * 1024,
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lectureforge-mcp",
        description="Run the local, model-independent LectureForge MCP server",
    )
    parser.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    parser.add_argument(
        "--host",
        default=os.environ.get("HOST", "127.0.0.1"),
        help="HTTP bind host (non-loopback requires remote auth configuration)",
    )
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")), help="HTTP port")
    parser.add_argument("--data-dir", type=Path, help="Application-owned project and artifact directory")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    run_server(transport=args.transport, host=args.host, port=args.port, data_dir=args.data_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["configure_service", "get_download_manager", "get_job_manager", "mcp", "run_server"]
