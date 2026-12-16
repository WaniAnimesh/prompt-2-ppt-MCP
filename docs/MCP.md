# LectureForge MCP server

## Goal and product boundary

LectureForge lets people use the LLM already available in their MCP host while LectureForge owns the presentation contract and deterministic output. No model API key is stored or used by the MCP server.

| Owner | Responsibilities |
|---|---|
| Connected LLM | Research, factual accuracy, citations, narrative, and complete Presentation IR |
| LectureForge | Schema, validation, layouts, rendering, immutable versions, and artifact delivery |
| User | Model choice, source approval, final review, and distribution |

MCP is the primary integration interface. Local mode uses `stdio` by default and writes only beneath an application-owned data directory. Remote Streamable HTTP requires an external OAuth/OIDC issuer and refuses non-loopback binding unless JWT verification is fully configured.

> **Legacy local web app (S2):** The standalone HTTP API and Next.js frontend (`compiler/app/server.py`, `compiler/app/planner.py`, `frontend/`) are legacy and excluded from the MCP container image.

## Capabilities

### Tools (15)

| Tool | Purpose | Writes data |
|---|---|---|
| `validate_presentation` | Validate complete Presentation IR (Schema v1.0, capacities, fit/overflow, WCAG contrast, and `unknown-field` errors) and return all errors/warnings with codes, paths, and suggestions | No |
| `render_presentation` | Render a new project or immutable revision (supports `async_mode=True`, includes slide-level `diff` against base version, writes PPTX provenance) | Yes |
| `revise_slides` | Apply targeted slide operations (`insert_after`, `replace`, `delete`, `move`, `set_theme`) by `slide_id` with `expected_base_version` and optional `dry_run=True`, proving untouched slides keep identical hashes | Yes (unless `dry_run`) |
| `preview_presentation` | Render cached PNG slide previews (or contact sheet) for a version, reporting any substituted fonts in `fonts_replaced` | Cache only |
| `get_job_status` | Poll status and result/error of an asynchronous render job started with `async_mode=True` | No |
| `list_projects` | List rendered projects using the project index | No |
| `get_project` | Read current project state, versions, and cached artifact references | No |
| `list_versions` | List immutable project versions | No |
| `diff_versions` | Compare two versions (`from_version`, `to_version`) and list added, removed, changed, and unchanged slides by `slide_id` and field | No |
| `get_presentation_ir` | Retrieve canonical IR for revision | No |
| `get_artifact` | Get safe metadata, resource URIs, and local `host_path` or `relative_path` | No |
| `get_download_link` | Issue a short-lived signed download URL (`/download/{token}`, default 10 min, max 1 hr) with rate limiting and audit logging | No |
| `delete_version` | Delete a specific version from a project (audit logged) | Yes |
| `delete_project` | Delete a project and all of its versions (audit logged) | Yes |
| `get_server_info` | Return server version (`1.0.0`), schema version (`1`), renderer profile (`template_v2`), limits, capabilities, and runtime metrics summary | No |

`render_presentation` omits `project_id` for a new deck. For small edits to an existing project, prefer `revise_slides` with `expected_base_version` (and optional `dry_run=True`); it uses a small operation payload and verifies that untouched slides keep identical content hashes. Stale base versions are rejected (`stale-base-version`), and previous versions are never overwritten. Every response and error includes a `request_id` for support correlation.

### Content & Output Features (1.0.0)

- **Frozen Schema v1.0 & Content model v2:** Supports 17 slide types (core 12 plus `image` with base64 + `alt_text`, `table`, `code`, `agenda`, `callout`) and 6 chart types (`column`, `line`, `horizontal_bar`, `stacked_bar`, `pie`, `scatter` with axis titles, `data_labels`, and `number_format`). See [SCHEMA_POLICY.md](SCHEMA_POLICY.md).
- **Template-based OOXML (`template_v2`):** Default renderer uses `default_template.pptx` with real masters, layouts, title placeholders, theme colors/fonts, real OOXML bullets (`a:buChar`), native slide number fields (`a:fld type="slidenum"`), alt text (`descr`), `lang` attributes, core properties, deterministic shape names, and PPTX provenance metadata (`structured_v1` and `legacy_v1` profiles remain supported). See [COMPATIBILITY_MATRIX.md](COMPATIBILITY_MATRIX.md).
- **Native OMML equations:** Pure-Python LaTeX-to-OMML (`<a14:m><m:oMathPara>`) conversion for editable PowerPoint equations, with honest `equation-fallback` warnings and LaTeX `descr` alt text for unsupported macros.
- **Fit & contrast validation:** Estimates text-box fill with Pillow font metrics (`text-overflow-risk` above 90%, `text-overflow` above 100%) and checks WCAG contrast ratios (`low-contrast`, 4.5:1 normal / 3:1 large).
- **Visible citations & References slide:** Slides with `sources` render a visible citation footer, and setting `presentation.include_references_slide: true` appends an automatic References slide.

### Resources

- `lectureforge://schema/presentation`
- `lectureforge://limits`
- `lectureforge://examples/gradient_descent`
- `lectureforge://projects/{project_id}/versions/{version}/artifacts/{artifact}`

Artifact names are allow-listed: `powerpoint`, `source_bundle`, `presentation_ir`, `manifest`, `validation`, and `python_source`. Project IDs and versions use strict formats, preventing model-supplied path traversal.

### Prompts

- `author_presentation` guides a host through schema → limits → planning → validation → rendering.
- `revise_presentation` guides retrieval → targeted edit → validation → immutable revision.

## Install from a source checkout

Python 3.11 or newer is required. The single source of truth for the package version is `compiler/__init__.py` (currently `1.0.0`). From the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e .
```

The main entry points are equivalent:

```powershell
.\.venv\Scripts\lectureforge-mcp.exe --help
.\.venv\Scripts\lectureforge.exe mcp --help
.\.venv\Scripts\python.exe -m compiler.app.mcp_server --help
```

## Connect an MCP host over stdio

Every host uses its own settings location, but the server definition has this shape. Use absolute paths and choose a data directory that the user controls:

```json
{
  "mcpServers": {
    "lectureforge": {
      "command": "C:\\absolute\\path\\to\\.venv\\Scripts\\python.exe",
      "args": [
        "-m",
        "compiler.app.mcp_server",
        "--data-dir",
        "C:\\absolute\\path\\to\\lectureforge-data"
      ]
    }
  }
}
```

The process uses `stdout` exclusively for MCP protocol messages. Structured JSON diagnostic logs go only to `stderr`.

## Docker distribution

`Dockerfile.mcp` builds a slim Python 3.12 image containing `python-pptx`, `Pillow`, `mcp`, `PyJWT`, and core fonts. Unused heavy system binaries (TeX Live, LibreOffice, Graphviz, Cairo) and legacy local web app files (`server.py`, `planner.py`) are not included. Equations use pure-Python native OMML (`<a14:m><m:oMathPara>`) with an `equation-fallback` warning and LaTeX `descr` alt text when unsupported commands appear. For optional LibreOffice-backed visual previews (`preview_presentation`), build the separate hardened `Dockerfile.preview` worker image (also available via `docker compose -f compose.mcp.yaml --profile preview`).

```powershell
docker build --file Dockerfile.mcp --tag lectureforge-mcp:1.0.0 .
```

An MCP host can launch the image over stdio. Set `LECTUREFORGE_HOST_DATA_DIR` to the same host path you mount at `/data` so the server returns `host_path` directly (otherwise it returns `relative_path` instead of an unreachable container path):

```json
{
  "mcpServers": {
    "lectureforge": {
      "command": "docker",
      "args": [
        "run",
        "--rm",
        "-i",
        "-e",
        "LECTUREFORGE_HOST_DATA_DIR=C:\\absolute\\path\\to\\lectureforge-data",
        "-v",
        "C:\\absolute\\path\\to\\lectureforge-data:/data",
        "lectureforge-mcp:1.0.0",
        "python",
        "-m",
        "compiler.app.mcp_server",
        "--data-dir",
        "/data"
      ]
    }
  }
}
```

On Linux and macOS, the container runs as UID `10001`; ensure the host directory is writable by UID `10001` or pass `--user "$(id -u):$(id -g)"`. See [README.md](../README.md) for Windows, Linux, and macOS examples.

## Local Streamable HTTP

For local client development:

```powershell
.\.venv\Scripts\lectureforge-mcp.exe --transport streamable-http --host 127.0.0.1 --port 8000 --data-dir .\local-data\mcp
```

Clients connect to `http://127.0.0.1:8000/mcp`. Health, readiness, metrics, and signed artifact downloads are served at `/health`, `/ready`, `/metrics`, and `/download/{token}`. Do not expose unauthenticated local mode to a network.

For hosted mode, configure `LECTUREFORGE_PUBLIC_URL`, `LECTUREFORGE_AUTH_ISSUER`, `LECTUREFORGE_AUTH_JWKS_URL`, and `LECTUREFORGE_AUTH_AUDIENCE`. The server then validates JWT signature, issuer, audience, expiry, and required scopes; publishes MCP protected-resource metadata; and isolates storage using `SHA-256(issuer + "\0" + subject)[:32]`. See [REMOTE_DEPLOYMENT.md](REMOTE_DEPLOYMENT.md).

## Expected model workflow

Ask the connected host to invoke the `author_presentation` prompt, or say:

> Create a 12-slide presentation on control-system stability for second-year engineering students. Use LectureForge, validate the complete deck, render it, and give me the PowerPoint artifact.

The host should read the schema, limits, and example, generate complete IR, call `validate_presentation`, repair all reported errors, then call `render_presentation`. Local results include `host_path` (when `LECTUREFORGE_HOST_DATA_DIR` is set) or `relative_path`, plus the MCP resource URI. Remote results expose only the MCP resource URI and never disclose the server filesystem.

## Storage layout

```text
DATA_DIR/
  projects/                                   # local mode
    index.json
    proj_<24 hex characters>/
      project.json
      versions/v1/output/
  tenants/                                    # authenticated remote mode
    <SHA-256(issuer + "\0" + subject)[:32]>/
      projects/
        proj_<24 hex characters>/
          project.json
          versions/v1/output/
```

Each successful version contains `lecture.pptx`, canonical `lecture.json`, `source_bundle.zip`, generated Python, validation results, equations, and a checksum manifest. Rendering occurs in a staging directory, which is promoted only after compilation succeeds.

## Verification

```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\scripts\verify.ps1 -ProjectPython .\.venv\Scripts\python.exe
```

See [ERRORS.md](ERRORS.md) for the full error/warning code catalog and [TROUBLESHOOTING.md](TROUBLESHOOTING.md) for common issues.

## Deliberate non-goals for this release

- No server-owned LLM or model key.
- No dependency on MCP sampling; the connected host produces IR directly.
- No public unauthenticated MCP endpoint.
- No built-in identity provider, billing, or public signup flow; bring an OAuth/OIDC provider.
- No horizontal scaling yet; the reference deployment deliberately caps the service at one instance.
- No automatic extraction of layouts and brand rules from arbitrary PPTX templates yet.
