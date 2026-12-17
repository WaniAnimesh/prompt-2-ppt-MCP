# LectureForge MCP

LectureForge lets any MCP-compatible LLM create, validate, revise, and export editable PowerPoint presentations. The connected LLM writes the content; LectureForge validates the contract and deterministically renders the `.pptx`.

## Use it locally with Docker

1. Clone and build the slim MCP image (the package version is defined in `compiler/__init__.py`, currently `1.0.0`):

```powershell
git clone https://github.com/WaniAnimesh/prompt-2-ppt-MCP.git
Set-Location prompt-2-ppt-MCP
docker build --file Dockerfile.mcp --tag lectureforge-mcp:1.0.0 .
```

2. Create a permanent data directory on your host machine:

**Windows (PowerShell):**

```powershell
New-Item -ItemType Directory -Force C:\absolute\path\to\lectureforge-data
```

**Linux / macOS:**

```bash
mkdir -p /absolute/path/to/lectureforge-data
```

> **Note (Linux / macOS permissions):** The container runs as non-root user `lectureforge` (UID `10001`). On Linux and macOS, bind-mounted directories must be writable by UID `10001` (`sudo chown -R 10001:10001 /absolute/path/to/lectureforge-data`), or pass `--user "$(id -u):$(id -g)"` to `docker run` so the container writes as your host user.

3. Add this server to your MCP client's configuration. Set `-e LECTUREFORGE_HOST_DATA_DIR=<host-path>` to the same host directory you mount at `/data` so returned artifact metadata includes the real `host_path` on your machine. (If `LECTUREFORGE_HOST_DATA_DIR` is omitted, LectureForge returns `relative_path` instead of an unreachable container path.)

**Windows:**

```json
{
  "mcpServers": {
    "lectureforge": {
      "command": "docker",
      "args": [
        "run", "--rm", "-i",
        "-e", "LECTUREFORGE_HOST_DATA_DIR=C:\\absolute\\path\\to\\lectureforge-data",
        "-v", "C:\\absolute\\path\\to\\lectureforge-data:/data",
        "lectureforge-mcp:1.0.0",
        "python", "-m", "compiler.app.mcp_server",
        "--data-dir", "/data"
      ]
    }
  }
}
```

**Linux:**

```json
{
  "mcpServers": {
    "lectureforge": {
      "command": "docker",
      "args": [
        "run", "--rm", "-i",
        "--user", "1000:1000",
        "-e", "LECTUREFORGE_HOST_DATA_DIR=/absolute/path/to/lectureforge-data",
        "-v", "/absolute/path/to/lectureforge-data:/data",
        "lectureforge-mcp:1.0.0",
        "python", "-m", "compiler.app.mcp_server",
        "--data-dir", "/data"
      ]
    }
  }
}
```

*(Replace `1000:1000` with your `id -u` and `id -g`, or `chown 10001:10001` the host directory and omit `--user`.)*

**macOS:**

```json
{
  "mcpServers": {
    "lectureforge": {
      "command": "docker",
      "args": [
        "run", "--rm", "-i",
        "-e", "LECTUREFORGE_HOST_DATA_DIR=/Users/yourname/lectureforge-data",
        "-v", "/Users/yourname/lectureforge-data:/data",
        "lectureforge-mcp:1.0.0",
        "python", "-m", "compiler.app.mcp_server",
        "--data-dir", "/data"
      ]
    }
  }
}
```

*(If your Docker runtime on macOS enforces UID mapping on bind mounts, pass `--user` with your host UID:GID or ensure the directory is writable by UID `10001`.)*

4. Restart the MCP client and confirm that `lectureforge` is connected.

5. Ask the LLM:

```text
Create a 10-slide presentation about renewable energy for university students. Use LectureForge, validate it, render it, and return the PowerPoint artifact.
```

6. Open the PowerPoint file using the `host_path` returned by `render_presentation` or `get_artifact` (when `LECTUREFORGE_HOST_DATA_DIR` is configured). If `LECTUREFORGE_HOST_DATA_DIR` is not set, combine your mounted data directory from step 2 with the returned `relative_path` (for example `<data-dir>/projects/<project_id>/versions/v1/output/lecture.pptx`).

## Highlights in 1.0.0

- **Frozen Schema v1.0 & Content model v2:** 17 slide types (adding `image` with base64 + `alt_text`, `table`, `code`, `agenda`, `callout`) and 6 chart types (`column`, `line`, `horizontal_bar`, `stacked_bar`, `pie`, `scatter` with axis titles, `data_labels`, and `number_format`). See [Schema v1.0 Policy](docs/SCHEMA_POLICY.md).
- **Template-based PowerPoint (`template_v2`):** Default renderer uses `default_template.pptx` with real slide masters, layouts, title placeholders, theme colors/fonts, OOXML bullets (`a:buChar`), slide number fields, alt text (`descr`), `lang` attributes, and PPTX provenance (`structured_v1` and `legacy_v1` profiles remain supported for reproducibility).
- **Native editable OMML equations:** Pure-Python LaTeX-to-OMML conversion (`<a14:m><m:oMathPara>`) with honest `equation-fallback` warnings and LaTeX `descr` alt text for unsupported macros.
- **Slide-level revisions & visual preview:** `revise_slides` (`insert_after`, `replace`, `delete`, `move`, `set_theme`, `dry_run`) edits single slides with minimal payloads while proving untouched slides stay unchanged; `preview_presentation` renders PNG previews (with hash caching and font-replacement reporting) backed by the hardened `Dockerfile.preview` worker image; `render_presentation(async_mode=True)` + `get_job_status` handle asynchronous jobs.
- **Fit & contrast engine:** Pillow font-metric overflow detection (`text-overflow-risk`, `text-overflow`), WCAG contrast checks (`low-contrast`), visible slide citations, `include_references_slide`, `diff_versions`, `get_download_link` (`/download/{token}`), `/ready`, and `/metrics`.

## Documentation

- [MCP server reference](docs/MCP.md) — all 15 tools, resources, prompts, local Python install, and storage layout.
- [Architecture](docs/ARCHITECTURE.md) — system boundaries, validation/render pipeline, and storage design.
- [Schema v1.0 Policy](docs/SCHEMA_POLICY.md) — Schema v1.0 freeze, deprecation window, and conformance suite.
- [Compatibility Matrix](docs/COMPATIBILITY_MATRIX.md) — PowerPoint Desktop/Web, Keynote, Google Slides, and LibreOffice Impress support.
- [Remote deployment guide (Cloud Run)](docs/REMOTE_DEPLOYMENT.md) — authenticated Streamable HTTP deployment on Google Cloud Run and `Dockerfile.preview` worker.
- [Cloudflare Containers deployment guide](docs/CLOUDFLARE_DEPLOYMENT.md) — deploy `Dockerfile.mcp` on Cloudflare Containers behind a Worker via `npx wrangler deploy`.
- [Error code catalog](docs/ERRORS.md) — stable error and warning codes, causes, and fixes.
- [Troubleshooting guide](docs/TROUBLESHOOTING.md) — diagnosing common setup, validation, and delivery issues.
- [Evaluation report](docs/EVALUATION_REPORT.md) — offline evaluation harness and 200-slide fit calibration results.
- [ENH-03 Visual preview spike](docs/SPIKE_ENH03_PREVIEW.md) & [ENH-05 Equation pipeline spike](docs/SPIKE_ENH05_EQUATIONS.md) — technical spike decisions.

## Legacy local web app (S2)

The standalone local HTTP API and Next.js browser UI (`compiler/app/server.py`, `compiler/app/planner.py`, `frontend/`, `Dockerfile`, `docker-compose.yml`, `scripts/run-local.ps1`) are **legacy** and are not included in the MCP container image (`Dockerfile.mcp`). New work targets the MCP server.
