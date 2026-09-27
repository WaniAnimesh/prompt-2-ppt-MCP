# LectureForge MCP server

## Goal and product boundary

LectureForge lets people use the LLM already available in their MCP host while LectureForge owns the presentation contract and deterministic output. No model API key is stored or used by the local MCP server.

| Owner | Responsibilities |
|---|---|
| Connected LLM | Research, factual accuracy, citations, narrative, and complete Presentation IR |
| LectureForge | Schema, validation, layouts, rendering, immutable versions, and artifact delivery |
| User | Model choice, source approval, final review, and distribution |

MCP is the integration interface. Local mode uses `stdio` by default and writes only beneath an application-owned data directory. Remote Streamable HTTP requires an external OAuth/OIDC issuer and refuses non-loopback binding unless JWT verification is fully configured.

## Capabilities

### Tools

| Tool | Purpose | Writes data |
|---|---|---|
| `validate_presentation` | Validate complete Presentation IR and return model-actionable errors | No |
| `render_presentation` | Render a new project or immutable revision | Yes |
| `list_projects` | List locally rendered projects | No |
| `get_project` | Read current project state, versions, and artifact references | No |
| `list_versions` | List immutable project versions | No |
| `get_presentation_ir` | Retrieve canonical IR for revision | No |
| `get_artifact` | Get safe metadata and resource/file URIs | No |

`render_presentation` omits `project_id` for a new deck. A revision supplies the existing `project_id` and its current version as `expected_base_version`. A stale version is rejected, and previous versions are never overwritten.

### Resources

- `lectureforge://schema/presentation`
- `lectureforge://examples/gradient_descent`
- `lectureforge://projects/{project_id}/versions/{version}/artifacts/{artifact}`

Artifact names are allow-listed: `powerpoint`, `source_bundle`, `presentation_ir`, `manifest`, `validation`, and `python_source`. Project ids and versions use strict formats, preventing model-supplied path traversal.

### Prompts

- `author_presentation` guides a host through schema → planning → validation → rendering.
- `revise_presentation` guides retrieval → targeted edit → validation → immutable revision.

## Install from a source checkout

Python 3.11 or newer is required. From the repository root:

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

The process uses stdout for MCP protocol messages. Diagnostic output must go to stderr.

## Docker distribution

The image includes the native rendering utilities used for equations and export:

```powershell
docker build --file Dockerfile.mcp --tag lectureforge-mcp:0.3.0 .
```

An MCP host can launch the image over stdio. Replace the host path with an absolute writable directory:

```json
{
  "mcpServers": {
    "lectureforge": {
      "command": "docker",
      "args": [
        "run",
        "--rm",
        "-i",
        "-v",
        "C:\\absolute\\path\\to\\lectureforge-data:/data",
        "lectureforge-mcp:0.3.0",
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

## Local Streamable HTTP

For local client development:

```powershell
.\.venv\Scripts\lectureforge-mcp.exe --transport streamable-http --host 127.0.0.1 --port 8000 --data-dir .\local-data\mcp
```

Clients connect to `http://127.0.0.1:8000/mcp`. Do not expose unauthenticated local mode to a network.

For hosted mode, configure `LECTUREFORGE_PUBLIC_URL`, `LECTUREFORGE_AUTH_ISSUER`, `LECTUREFORGE_AUTH_JWKS_URL`, and `LECTUREFORGE_AUTH_AUDIENCE`. The server then validates JWT signature, issuer, audience, expiry, and required scopes; publishes MCP protected-resource metadata; and isolates storage using a hash of the verified issuer and subject. See [REMOTE_DEPLOYMENT.md](REMOTE_DEPLOYMENT.md).

## Expected model workflow

Ask the connected host to invoke the `author_presentation` prompt, or say:

> Create a 12-slide presentation on control-system stability for second-year engineering students. Use LectureForge, validate the complete deck, render it, and give me the PowerPoint artifact.

The host should read the schema and example, generate complete IR, call `validate_presentation`, repair all errors, then call `render_presentation`. Local results include a file URI and MCP resource URI. Remote results expose only the MCP resource URI and never disclose the server filesystem.

## Storage layout

```text
DATA_DIR/
  projects/                         # local mode
  tenants/                          # authenticated remote mode
    <sha256 issuer+subject>/
      projects/
        proj_<24 hex characters>/
          project.json
          versions/v1/output/
```

Each successful version contains `lecture.pptx`, canonical `lecture.json`, `source_bundle.zip`, generated Python, validation results, equations, and a checksum manifest. Rendering occurs in a staging directory, which is promoted only after compilation succeeds.

## Verification

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\scripts\verify.ps1 -ProjectPython .\.venv\Scripts\python.exe
```

The MCP contract test connects to the server in memory, lists tools/resources/prompts, calls validation through MCP, reads the schema resource, and renders/version-checks through the underlying service.

## Deliberate non-goals for this release

- No server-owned LLM or model key.
- No dependency on MCP sampling; the connected host produces IR directly.
- No public unauthenticated MCP endpoint.
- No built-in identity provider, billing, or public signup flow; bring an OAuth/OIDC provider.
- No horizontal scaling yet; the reference deployment deliberately caps the service at one instance.
- No automatic extraction of layouts and brand rules from arbitrary PPTX templates yet.
