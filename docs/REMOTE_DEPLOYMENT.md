# Remote MCP deployment

## Goal

Publish one authenticated MCP endpoint that people can connect to from an MCP-capable LLM host, while GitHub owns source, testing, image releases, provenance, and deployment automation.

```text
GitHub source -> CI -> GHCR image -> Cloud Run -> HTTPS /mcp
                                            \-> mounted object storage
OAuth/OIDC issuer -> signed access token ----------^
```

## Security boundary

LectureForge is an OAuth resource server, not an authorization server. Bring an OAuth/OIDC provider that issues asymmetric JWT access tokens and publishes a JWKS endpoint. Each token must contain:

- `iss`: exact configured issuer URL
- `aud`: configured LectureForge audience
- `sub`: stable user identifier
- `exp`: expiry time
- `scope` or `scp`: must include `lectureforge:use`

Only `RS*`, `PS*`, `ES*`, and `EdDSA` verification algorithms are accepted. Remote startup fails on partial auth configuration. Non-loopback HTTP is rejected without auth. Authenticated storage is keyed by `SHA-256(issuer + subject)`, and remote artifact metadata omits local paths.

The `/health` route is intentionally public. `/mcp` is protected by the application. Cloud Run therefore uses `--allow-unauthenticated`; this permits the MCP OAuth flow to reach the app but does not make MCP calls anonymous.

## 1. Publish to GHCR

The `Publish MCP container` workflow runs for `v*` tags and can also be dispatched manually. It publishes immutable semantic-version and commit-SHA tags with a build-provenance attestation.

```powershell
git tag v0.3.0
git push origin v0.3.0
```

The resulting image is `ghcr.io/wanianimesh/prompt-2-ppt-mcp:0.3.0`. GitHub packages default to private. Keep it private while testing, or explicitly make only the package public when you are ready for unauthenticated pulls. Making a package public is effectively irreversible, so do not do it as part of automation.

## 2. Prepare Google Cloud once

Create:

1. An Artifact Registry Docker repository. The deploy workflow copies the exact GHCR image into it because Cloud Run pulls natively from Artifact Registry.
2. A Cloud Storage bucket for `/data`.
3. A runtime service account with read/write access to that bucket.
4. A deploy service account trusted by GitHub Actions through Workload Identity Federation; avoid long-lived JSON keys.
5. A Cloud Run service name and, preferably, a custom HTTPS domain such as `mcp.example.com`.

The bucket is mounted with the container user's UID/GID. Cloud Storage mounts are not transactional filesystems, so the workflow sets concurrency and maximum instances to one. Do not raise either value until project metadata is moved to a database and render jobs are coordinated externally.

## 3. Configure the GitHub `production` environment

Secrets:

| Name | Meaning |
|---|---|
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | Full Workload Identity provider resource name |
| `GCP_DEPLOY_SERVICE_ACCOUNT` | Deploy service-account email |

Variables:

| Name | Example |
|---|---|
| `GCP_PROJECT_ID` | `lectureforge-prod` |
| `GCP_REGION` | `asia-south1` |
| `GCP_ARTIFACT_REPOSITORY` | `lectureforge` |
| `CLOUD_RUN_SERVICE` | `lectureforge-mcp` |
| `CLOUD_RUN_RUNTIME_SERVICE_ACCOUNT` | `lectureforge-runtime@...iam.gserviceaccount.com` |
| `CLOUD_RUN_DATA_BUCKET` | `lectureforge-prod-data` |
| `LECTUREFORGE_PUBLIC_URL` | `https://mcp.example.com/mcp` |
| `LECTUREFORGE_AUTH_ISSUER` | `https://identity.example.com` |
| `LECTUREFORGE_AUTH_JWKS_URL` | `https://identity.example.com/.well-known/jwks.json` |
| `LECTUREFORGE_AUTH_AUDIENCE` | `https://mcp.example.com/mcp` |

Protect the environment with reviewer approval if desired.

## 4. Deploy

Run **Actions -> Deploy MCP to Cloud Run -> Run workflow**, entering a GHCR tag that already exists. The workflow authenticates without a static cloud key, pulls the GHCR image, pushes the same image to Artifact Registry, and deploys it.

For the first deployment, decide the final public URL before configuring the identity provider. If using Cloud Run's generated URL, create the service once with a placeholder HTTPS `LECTUREFORGE_PUBLIC_URL`, read the generated service URL, set `<service-url>/mcp` as the GitHub variable and OAuth audience, then redeploy before allowing clients.

Verify:

```text
GET https://mcp.example.com/health       -> 200
POST https://mcp.example.com/mcp         -> 401 without a bearer token
```

Then add `https://mcp.example.com/mcp` as a custom MCP connector in the chosen host. That host must be able to complete authorization with your issuer and request `lectureforge:use`.

## Operational limits before wider release

This is a safe single-instance beta boundary, not yet a high-scale SaaS architecture. Before opening public signup, add per-user quotas and rate limits at the edge, render work in disposable jobs with CPU/memory/time limits, scan user-uploaded templates, move metadata to a transactional database, issue short-lived signed downloads when artifacts outgrow MCP responses, and implement retention/deletion controls. Keep the service private to invited identities until those controls exist.
