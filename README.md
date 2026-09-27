# LectureForge

LectureForge is a model-independent presentation engine. An LLM authors a strict Presentation IR through MCP; deterministic Python validates it and produces an editable PowerPoint plus a reproducible source bundle. It can run locally or as an OAuth-protected remote MCP resource server and does not require an AWS or model API key.

## Implemented project structure

- `frontend/`: React/Next.js UI for topic input, template upload, status, revisions, versions, and downloads.
- `compiler/app/mcp_server.py`: MCP tools, resources, prompts, and local transports.
- `compiler/app/mcp_service.py`: cloud-independent validation, immutable versioning, storage, and artifact delivery.
- `backend/lambda_api/`: API Gateway Lambda routes for projects, generation, revisions, status, versions, and presigned URLs.
- `backend/bedrock_planner/`: Bedrock content architecture and revision planning.
- `backend/validation_helper/`: deterministic IR validation and version recording.
- `compiler/`: Python, python-pptx, matplotlib, Graphviz, LaTeX, and LibreOffice-ready Fargate compiler.
- `infrastructure/template.yaml`: S3, DynamoDB, API Gateway, Lambda, Step Functions, ECS Fargate, CloudFront, IAM, and logs.
- `scripts/push-ecr.ps1`: repeatable Docker build and ECR push using AWS CLI.
- `schemas/` and `examples/`: Presentation IR contract and verified example.

The MCP setup is in [docs/MCP.md](docs/MCP.md). The GHCR and Cloud Run release path is in [docs/REMOTE_DEPLOYMENT.md](docs/REMOTE_DEPLOYMENT.md). The optional legacy AWS component map remains in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Run as an MCP server

Install the project in a virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

Configure an MCP host to launch this command over `stdio`:

```text
C:\absolute\path\to\.venv\Scripts\python.exe -m compiler.app.mcp_server --data-dir C:\absolute\path\to\lectureforge-data
```

The server exposes the Presentation IR schema and example, authoring and revision prompts, validation, rendering, project/version inspection, and artifact retrieval. Generated files remain under the configured data directory. See [docs/MCP.md](docs/MCP.md) for a complete client configuration and tool contract.

## Run locally

Prerequisites: Python 3.11+, Node.js 22+, and Docker Desktop.

Install dependencies:

```powershell
python -m pip install -r requirements.txt
Set-Location frontend
npm install
Set-Location ..
```

Start the local API in terminal 1:

```powershell
python -m compiler.app.main serve --host 127.0.0.1 --port 8080
```

Start the frontend in terminal 2:

```powershell
Set-Location frontend
npm run dev
```

Open `http://localhost:3000`. The local API follows the cloud API contract and stores projects under `local-data/`. Its offline planner is deterministic; AWS replaces that planner with Bedrock.

Or start both development services with one command (stop with Ctrl+C):

```powershell
.\scripts\run-local.ps1
```

Alternatively, start both services with Docker:

```powershell
docker compose up --build
```

## Verify locally

```powershell
.\scripts\verify.ps1
```

The compiler writes `lecture.pptx`, canonical JSON, generated Python, validation results, assets, equations, a manifest, and `source_bundle.zip`.

## Publish and host the remote MCP

Tagged releases build `Dockerfile.mcp` and publish a versioned image to:

```text
ghcr.io/wanianimesh/prompt-2-ppt-mcp:<version>
```

The remote server validates asymmetric JWT access tokens from your OAuth/OIDC provider, requires the `lectureforge:use` scope, and stores each issuer/subject in a separate hashed tenant directory. It never returns server filesystem paths. Configure the production GitHub environment and run the **Deploy MCP to Cloud Run** workflow; see [docs/REMOTE_DEPLOYMENT.md](docs/REMOTE_DEPLOYMENT.md) for the exact variables, identity-provider contract, and first deployment sequence.

## Optional legacy AWS deployment

The MCP path does not require AWS. The earlier hosted architecture is retained for compatibility; follow [docs/AWS_DEPLOYMENT.md](docs/AWS_DEPLOYMENT.md) only if you intentionally want that deployment.

## Current boundary

MCP validation, deterministic rendering, immutable versions, OAuth/JWT verification, tenant-separated storage, container publishing, and a Cloud Run reference deployment are implemented. Uploaded templates are accepted by the web/API path, but extracting and applying a design system from an arbitrary PPTX remains a later compiler enhancement. The reference hosted deployment is intentionally limited to one instance until metadata moves to transactional storage and rendering moves to isolated jobs.
