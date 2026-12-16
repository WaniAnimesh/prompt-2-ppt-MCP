# LectureForge architecture

LectureForge is a model-independent presentation compiler exposed as a Model Context Protocol (MCP) server. The connected LLM in the user's MCP host authors the structured Presentation IR; deterministic Python validates the contract and renders editable PowerPoint (`.pptx`) decks and versioned artifacts.

> **Legacy surfaces:** The local HTTP API and Next.js web UI (`compiler/app/server.py`, `compiler/app/planner.py`, `frontend/`) are **legacy (S2)** and frozen. The earlier AWS serverless stack (S3) was archived at local git tag `aws-legacy-0.2` and removed from the repository.

```mermaid
flowchart LR
    User["User"] --> Host["MCP Host"]
    Host <--> Model["Connected LLM"]
    Host -->|"stdio or HTTPS /mcp"| Server["LectureForge MCP Server<br/>compiler/app/mcp_server.py"]
    Server --> Auth["JWT / OIDC Auth (Remote)<br/>remote_auth.py"]
    Server --> Service["MCP Service & Limits<br/>mcp_service.py, limits.py"]
    Service --> Validator["Contract Validator<br/>models/, validation/, errors.py"]
    Service --> Renderer["Deterministic Renderer<br/>render.py, export.py"]
    Service --> Store[("Versioned Data Directory<br/>projects / versions / output")]
    Server -.->|"JSON lines (stderr)"| Logs["Structured Logs<br/>logging_utils.py"]
```

## Core boundaries

| Component | Responsibility |
|---|---|
| Connected LLM (in MCP host) | Research, factual accuracy, citations, narrative, and complete Presentation IR |
| `compiler/app/limits.py` | Single source of truth for schema version, renderer profile, slide capacities, and hard limits (`lectureforge://limits`) |
| `compiler/app/errors.py` | Centralized registry of stable error/warning codes and actionable issue structures |
| `compiler/app/models/` & `compiler/app/validation/` | Full-deck validation collecting all errors and warnings in one pass (capped and sorted by severity) with JSON Pointer paths and suggestions |
| `compiler/app/render.py` & `compiler/app/export.py` | Deterministic `python-pptx` rendering (16:9 and 4:3 fractional grid), equation fallback warnings with LaTeX alt text, and deterministic ZIP/manifest export |
| `compiler/app/mcp_service.py` | Project lifecycle, immutable version staging and atomic promotion, cached manifest hashes, project index, deletion, and host/relative path resolution |
| `compiler/app/mcp_server.py` & `remote_auth.py` | MCP tools, resources, prompts, structured stderr logging, `request_id` correlation, and remote OAuth/OIDC JWT verification |

## Request flow

1. The connected LLM reads `lectureforge://schema/presentation`, `lectureforge://limits`, and `lectureforge://examples/gradient_descent`.
2. The LLM authors a complete Presentation IR and calls `validate_presentation`.
3. The validator checks the entire deck in one call and returns all errors and warnings (up to the configured cap), each with `code`, `severity`, `slide_id`, JSON Pointer `path`, `message`, and `suggestion`.
4. The LLM fixes reported issues and calls `render_presentation` (supplying `project_id` and `expected_base_version` for revisions).
5. The service enforces hard limits before rendering, renders into a temporary staging directory, writes a deterministic `source_bundle.zip` and `manifest.json` with SHA-256 hashes, and atomically promotes the staging directory to `versions/vN`.
6. The response returns the version metadata, artifact catalog, and `request_id`. In local mode, `host_path` is returned when `LECTUREFORGE_HOST_DATA_DIR` is set (otherwise `relative_path`). In remote mode, only `lectureforge://` resource URIs are returned.

## Storage layout

```text
DATA_DIR/
  projects/                                   # local mode
    index.json                                # cached project index
    proj_<24 hex>/
      project.json                            # current project state
      versions/vN/output/
        lecture.pptx                          # deterministic PowerPoint output
        lecture.json                          # canonical Presentation IR
        source_bundle.zip                     # deterministic ZIP bundle
        manifest.json                         # checksums, schema/renderer versions
        validation.json                       # validation report
        lecture.py                            # rebuild script
        README.md                             # bundle instructions
        equations/                            # LaTeX sources
        assets/
  tenants/                                    # authenticated remote mode
    <SHA-256(issuer + "\0" + subject)[:32]>/
      projects/...
```

## Runtime and deployment

- **Local mode (`stdio`):** Runs natively via Python or inside the slim `Dockerfile.mcp` container (`python:3.12-slim` with `python-pptx`, `Pillow`, `mcp`, `PyJWT`, and core fonts). Diagnostic logs are written as JSON lines exclusively to `stderr` so `stdout` remains clean for MCP protocol frames.
- **Remote mode (`streamable-http`):** Requires asymmetric OAuth/OIDC JWT configuration (`RS*`, `PS*`, `ES*`, `EdDSA`), isolates tenant storage by `SHA-256(issuer + "\0" + subject)[:32]`, and exposes `/health` plus authenticated `/mcp`. See [REMOTE_DEPLOYMENT.md](REMOTE_DEPLOYMENT.md).
