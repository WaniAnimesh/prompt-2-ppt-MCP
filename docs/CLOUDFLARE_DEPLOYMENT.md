# Deploying LectureForge MCP on Cloudflare Containers

LectureForge can be deployed on **Cloudflare Containers** behind a lightweight Cloudflare Worker (`cloudflare/worker.ts`) that forwards all requests (`/mcp`, `/health`, `/ready`, `/metrics`, `/download/{token}`, and OAuth protected-resource metadata routes) to a single container instance built from `Dockerfile.mcp`.

```text
MCP Host -> HTTPS -> Cloudflare Worker (cloudflare/worker.ts)
                         \-> Durable Object Container (LectureForgeContainer, port 8000)
                               \-> Dockerfile.mcp (Streamable HTTP + OAuth/OIDC JWT auth)
```

> [!WARNING]
> **Container disk is ephemeral.** On Cloudflare Containers, `/data` (all projects, versions, and rendered `.pptx` / `.zip` artifacts) is stored on ephemeral container disk and is **lost whenever the container sleeps** (after `sleepAfter = "15m"` of inactivity) **or restarts**. Download artifacts promptly after rendering, or wait for persistent object storage (for example Cloudflare R2 behind `ArtifactStore` and an external `MetadataStore`), which is planned future work.

---

## Prerequisites

1. **Cloudflare Workers Paid plan:** Cloudflare Containers require the **Workers Paid plan** (not supported on the Free tier).
2. **Docker runtime:** Building `./Dockerfile.mcp` via `npx wrangler deploy` requires a Docker-compatible runtime (Docker Desktop, Colima, or Linux Docker Engine) running on the machine that executes the deploy.
3. **Node.js 20+ and npm:** Needed for `wrangler` and `@cloudflare/containers`.
4. **External OAuth/OIDC provider:** `Dockerfile.mcp` binds `HOST=0.0.0.0`, and `compiler/app/mcp_server.py` refuses to start on a non-loopback address unless asymmetric JWT authentication (`RS*`, `PS*`, `ES*`, or `EdDSA`) is fully configured.

---

## Workers Builds vs. Local `npx wrangler deploy`

- **Cloudflare Workers Builds (Git integration):**
  - For Container Workers, production deployments must run **`npx wrangler deploy`** (not `wrangler versions upload`, which does not update container images). Preview URLs are also not generated for Workers using Durable Objects / Containers.
  - Because building `./Dockerfile.mcp` requires a Docker daemon, managed Workers Builds runners can fail or be restricted when building container images locally. If Workers Builds cannot reach a Docker daemon in your environment, deploy locally with `npx wrangler deploy` (below) or from GitHub Actions where Docker is available.
  - **Optional — stopping auto `pip install`:** Workers Builds detects `requirements.txt` at the repository root and automatically runs `pip install -r requirements.txt` during the build phase. This is harmless (the Worker only bundles `cloudflare/worker.ts`, while `Dockerfile.mcp` installs Python dependencies inside the container). To skip it, set a custom **Build command** in Cloudflare Dashboard (**Settings -> Builds**) such as `npm ci`, and keep **Deploy command** as `npx wrangler deploy`.

---

## 1. Install Worker Dependencies

From the repository root:

```bash
npm ci
```

---

## 2. Configure Secrets

Set your public MCP endpoint URL and OAuth/OIDC provider settings as Cloudflare Worker secrets. **Never commit secret values to `wrangler.jsonc` or the repository.**

Your public URL has the form:

```text
https://<worker-name>.<your-subdomain>.workers.dev/mcp
```

(Or `https://mcp.example.com/mcp` if you attach a custom domain.) Use this exact URL for both `LECTUREFORGE_PUBLIC_URL` and your OAuth audience (`LECTUREFORGE_AUTH_AUDIENCE`).

### Required secrets

```bash
npx wrangler secret put LECTUREFORGE_PUBLIC_URL
# Example: https://lectureforge-mcp.<subdomain>.workers.dev/mcp

npx wrangler secret put LECTUREFORGE_AUTH_ISSUER
# Example: https://identity.example.com

npx wrangler secret put LECTUREFORGE_AUTH_JWKS_URL
# Example: https://identity.example.com/.well-known/jwks.json

npx wrangler secret put LECTUREFORGE_AUTH_AUDIENCE
# Example: https://lectureforge-mcp.<subdomain>.workers.dev/mcp
```

### Recommended secret (signed `/download/{token}` links)

```bash
npx wrangler secret put LECTUREFORGE_DOWNLOAD_SECRET
# Example: output of `openssl rand -hex 32`
```

Setting `LECTUREFORGE_DOWNLOAD_SECRET` keeps HMAC-signed download tokens consistent across container restarts (until the token TTL expires and while the container filesystem still holds the file). If omitted, the server generates a random secret per process.

### Optional overrides

Set any of these only if you need non-default values:

| Secret / Variable | Default | Purpose |
|---|---|---|
| `LECTUREFORGE_AUTH_ALGORITHMS` | `RS256` | Allowed asymmetric JWT algorithms (`RS*`, `PS*`, `ES*`, `EdDSA`) |
| `LECTUREFORGE_AUTH_SCOPES` | `lectureforge:use` | Required OAuth scope(s) |
| `LECTUREFORGE_DOWNLOAD_BASE_URL` | Derived from `LECTUREFORGE_PUBLIC_URL` without `/mcp` | Explicit base URL for `/download/{token}` links |
| `LECTUREFORGE_DEFAULT_AUTHOR` | `LectureForge` | Default PowerPoint document author property |

---

## 3. Deploy

Ensure Docker is running, authenticate Wrangler (`npx wrangler login`) if deploying locally, and run:

```bash
npx wrangler deploy
```

Wrangler reads `wrangler.jsonc`, builds `./Dockerfile.mcp` (using `.dockerignore` to exclude `node_modules/`, `frontend/`, `tests/`, `docs/`, and `.git/`), pushes the image to Cloudflare's managed container registry, applies the `new_sqlite_classes` Durable Object migration, and deploys the Worker.

> **Note on first deploy:** If you do not yet know your `<subdomain>.workers.dev` URL, deploy once (or check your Workers subdomain in the Cloudflare Dashboard), configure your OAuth/OIDC provider with `https://lectureforge-mcp.<subdomain>.workers.dev/mcp`, set the secrets in Step 2, and re-run `npx wrangler deploy`.

---

## 4. Verify the Deployment

```text
GET  https://lectureforge-mcp.<subdomain>.workers.dev/health                              -> 200
GET  https://lectureforge-mcp.<subdomain>.workers.dev/ready                               -> 200
GET  https://lectureforge-mcp.<subdomain>.workers.dev/metrics                             -> 200
GET  https://lectureforge-mcp.<subdomain>.workers.dev/.well-known/oauth-protected-resource -> 200
POST https://lectureforge-mcp.<subdomain>.workers.dev/mcp                                 -> 401 without a bearer token
```

Then add `https://lectureforge-mcp.<subdomain>.workers.dev/mcp` as a custom MCP connector in your MCP host.

---

## Configuration Reference

- `wrangler.jsonc` — declares `LectureForgeContainer` (`image: "./Dockerfile.mcp"`, `max_instances: 1`), the `LECTUREFORGE` Durable Object binding, and the `v1` `new_sqlite_classes` migration.
- `cloudflare/worker.ts` — extends `Container` from `@cloudflare/containers` (`defaultPort = 8000`, `sleepAfter = "15m"`), injects Worker secrets into container `envVars`, and forwards all incoming requests via `getContainer(env.LECTUREFORGE, "default").fetch(request)`.
- `.dockerignore` — excludes `node_modules`, `frontend`, `cloudflare`, `tests`, `docs`, `scripts`, `.git`, and `.wrangler` from the `Dockerfile.mcp` build context.
