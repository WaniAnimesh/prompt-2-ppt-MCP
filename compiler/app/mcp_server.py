from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import threading
from typing import Any

from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from starlette.requests import Request
from starlette.responses import JSONResponse

from .mcp_service import PresentationService
from .remote_auth import JwtTokenVerifier, RemoteAuthConfig


SERVER_INSTRUCTIONS = """
LectureForge converts complete, validated Presentation IR into editable PowerPoint files.
The connected model owns research, factual accuracy, citations, and narrative planning.
LectureForge owns the schema, structural validation, deterministic rendering, immutable
versions, and artifact delivery. Read the presentation schema and an example before
authoring a deck. Validate IR before rendering it. To revise a deck, retrieve its current
IR, make the requested changes while preserving unaffected slides, validate the complete
replacement IR, and render it into the same project with expected_base_version set.
""".strip()


_remote_auth = RemoteAuthConfig.from_env()
mcp = MCPServer(
    name="LectureForge",
    instructions=SERVER_INSTRUCTIONS,
    token_verifier=JwtTokenVerifier(_remote_auth) if _remote_auth else None,
    auth=_remote_auth.auth_settings() if _remote_auth else None,
)
_service = PresentationService(expose_local_paths=_remote_auth is None)
_tenant_services: dict[str, PresentationService] = {}
_tenant_services_lock = threading.Lock()


def configure_service(data_dir: str | Path | None = None) -> PresentationService:
    """Configure the application-owned data directory before the server starts."""
    global _service, _tenant_services
    _service = PresentationService(data_dir, expose_local_paths=_remote_auth is None)
    with _tenant_services_lock:
        _tenant_services = {}
    return _service


def _request_service() -> PresentationService:
    """Return local storage for stdio, or an issuer/subject-isolated remote tenant."""
    token = get_access_token()
    if token is None:
        return _service

    subject = (token.subject or token.client_id).strip()
    issuer = str((token.claims or {}).get("iss", "")).strip()
    if not subject or not issuer:
        raise PermissionError("The access token does not identify a stable issuer and subject")
    tenant_key = hashlib.sha256(f"{issuer}\0{subject}".encode("utf-8")).hexdigest()[:32]
    with _tenant_services_lock:
        service = _tenant_services.get(tenant_key)
        if service is None:
            service = PresentationService(
                _service.data_dir / "tenants" / tenant_key,
                expose_local_paths=False,
            )
            _tenant_services[tenant_key] = service
        return service


@mcp.tool()
def validate_presentation(presentation: dict[str, Any], include_canonical: bool = False) -> dict[str, Any]:
    """Validate complete Presentation IR without writing files.

    Call this before render_presentation. Set include_canonical when the model needs
    LectureForge's normalized form with default theme fields filled in.
    """
    return _request_service().validate(presentation, include_canonical=include_canonical)


@mcp.tool()
def render_presentation(
    presentation: dict[str, Any],
    project_id: str | None = None,
    expected_base_version: str | None = None,
) -> dict[str, Any]:
    """Render complete Presentation IR into an editable PPTX and source bundle.

    Omit project_id for a new project. For a revision, pass the existing project_id
    and its current version as expected_base_version. Each successful call creates a
    new immutable version; it never overwrites an earlier deck.
    """
    return _request_service().render(
        presentation,
        project_id=project_id,
        expected_base_version=expected_base_version,
    )


@mcp.tool()
def list_projects() -> dict[str, Any]:
    """List locally rendered presentation projects, most recently updated first."""
    return _request_service().list_projects()


@mcp.tool()
def get_project(project_id: str) -> dict[str, Any]:
    """Get one project's current state, immutable versions, and artifact references."""
    return _request_service().get_project(project_id)


@mcp.tool()
def list_versions(project_id: str) -> dict[str, Any]:
    """List all successfully rendered versions of a presentation project."""
    return _request_service().list_versions(project_id)


@mcp.tool()
def get_presentation_ir(project_id: str, version: str = "latest") -> dict[str, Any]:
    """Read the canonical Presentation IR for a project version or the latest version."""
    return _request_service().get_presentation_ir(project_id, version)


@mcp.tool()
def get_artifact(project_id: str, artifact: str, version: str = "latest") -> dict[str, Any]:
    """Get safe metadata and resource/file URIs for one generated artifact.

    Artifact choices are powerpoint, source_bundle, presentation_ir, manifest,
    validation, and python_source.
    """
    return _request_service().get_artifact(project_id, version, artifact)


@mcp.resource("lectureforge://schema/presentation")
def presentation_schema() -> str:
    """The authoritative JSON Schema for complete Presentation IR."""
    return _request_service().read_schema()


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
    return JSONResponse({"status": "ok", "service": "lectureforge-mcp"})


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
1. Read lectureforge://schema/presentation and
   lectureforge://examples/gradient_descent.
2. Plan one narrative with a clear opening, development, application, and close.
3. Produce complete Presentation IR. Use only supported slide types. Keep slide titles
   concise, avoid dense bullets, attach sources to factual or quantitative claims, and
   mark synthetic chart data clearly in speaker notes.
4. Call validate_presentation. Correct every error before continuing.
5. Call render_presentation without project_id.
6. Return the project id, version, PowerPoint artifact reference, and any warnings.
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
2. Call get_presentation_ir for the requested version.
3. Modify the complete IR while preserving unaffected slides, citations, teaching flow,
   and stable slide ids wherever practical.
4. Call validate_presentation and correct every error.
5. Call render_presentation with project_id={project_id} and expected_base_version set
   to the current version reported by get_project.
6. Return the new version, PowerPoint artifact reference, and any warnings.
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


__all__ = ["configure_service", "mcp", "run_server"]
