# LectureForge Troubleshooting Guide

This guide covers the ten most common support issues for LectureForge MCP, how to diagnose each issue using `request_id` and structured stderr logs, and how to resolve it.

For a complete list of error and warning codes, see [ERRORS.md](ERRORS.md).

## First Step: Collect Diagnostics

Every LectureForge MCP tool response and error includes a `request_id` (for example, `req_a1b2c3d4e5f60708`).

1. Copy the `request_id` and error `code` from the tool response.
2. Search the server's **stderr** JSON-lines logs for that `request_id`:
   ```json
   {"timestamp":"2026-12-13T10:00:00+00:00","level":"ERROR","event":"tool_call","request_id":"req_a1b2c3d4e5f60708","tool":"render_presentation","duration_ms":12.4,"outcome":"error","error_code":"limit-exceeded"}
   ```
3. Call `get_server_info` to confirm the server `version`, `schema_version`, `renderer_profile`, active `limits`, and `features`.
4. Read `lectureforge://limits` to inspect slide, text, IR byte, version, and project limits.

> **Note:** Structured logs are written strictly to `stderr` so `stdout` remains clean for the MCP stdio protocol. Logs never contain Presentation IR text, usernames, or bearer tokens.

---

## 1. "I cannot find my file."

### Likely Cause
- In Docker / container mode, the server writes files inside the container's data directory (for example `/data/projects/...`). Without host path mapping, the server cannot know the path on your host machine.
- In remote HTTP mode, the server intentionally omits server filesystem paths and returns an MCP `resource_uri` (`lectureforge://projects/.../artifacts/powerpoint`).

### How to Diagnose
Inspect the `artifacts.powerpoint` object returned by `render_presentation` or `get_artifact`:
- If `host_path` is present, open that path directly on your host machine.
- If `relative_path` and `hint` (`"Open the data folder that you mounted."`) are present, `LECTUREFORGE_HOST_DATA_DIR` is not set.
- If only `resource_uri` is present, you are connected to a remote server.

### How to Fix
- **Docker (local mode):** Pass `-e LECTUREFORGE_HOST_DATA_DIR=<your-host-folder>` matching the host side of your `-v <your-host-folder>:/data` bind mount. Restart the container and re-run `get_artifact` or `render_presentation`.
- **Docker (permission issues on Linux/macOS):** The container runs as UID `10001`. Ensure your mounted host folder is writable by UID `10001` or pass `--user "$(id -u):$(id -g)"`.
- **Remote mode:** Use your MCP host to read the `resource_uri` returned in the artifact metadata.

---

## 2. "Text runs off the slide."

### Likely Cause
Slide boxes have fixed dimensions. Very long titles, dense bullet lists, or long bullet text can exceed the visual box height even when the deck structure is valid.

### How to Diagnose
- Check the `warnings` array in the `validate_presentation` and `render_presentation` responses (for example, `long-title`, `dense-bullets`, or `text-limit-warning`).
- Inspect `validation.json` inside the version's output folder.
- Check `lectureforge://limits` for recommended text and item budgets.

### How to Fix
- Shorten slide titles (target 72 characters or fewer).
- Keep bullet counts at 4 to 6 concise items per slide.
- Split dense slides into two focused slides and re-render with `expected_base_version`.

---

## 3. "Some of my bullets or fields are missing."

### Likely Cause
- **Slide capacity exceeded:** Certain slide types have fixed capacities (for example, `summary` supports at most 4 bullets, `process` at most 5 steps, `concept` at most 4 side items, and `equation_explanation` 1 equation). LectureForge now rejects decks that exceed these capacities with `capacity-exceeded` instead of silently dropping items.
- **Unknown field names:** The model used a field name not in the schema (such as `speaker_notes` instead of `notes`, or `image` / `layout`). LectureForge reports an `unknown-field` warning with the closest valid field name.

### How to Diagnose
- Check `errors` and `warnings` from `validate_presentation`.
- Look for `code: "capacity-exceeded"` or `code: "unknown-field"`, along with `slide_id`, `path`, and `suggestion`.

### How to Fix
- Follow the `suggestion` field on each issue (for example, rename `speaker_notes` to `notes`, or split a 6-bullet `summary` slide into two slides).
- Call `validate_presentation` again until `errors` is empty and all `unknown-field` warnings are resolved.

---

## 4. "It said valid, then it failed."

### Likely Cause
In older releases (0.3.x), `validate_presentation` did not check 4:3 aspect-ratio geometry or non-finite (`NaN`/`Infinity`) chart numbers, causing `render_presentation` to fail after validation succeeded.

### How to Diagnose
1. Confirm you are running version `0.4.0` or later via `get_server_info`.
2. Check the `request_id` and `error_code` returned by `render_presentation`.
3. Look for `code` values such as `non-finite-number`, `geometry-error`, `limit-exceeded`, or `render-timeout`.

### How to Fix
- Run `validate_presentation` on the exact IR payload being passed to `render_presentation` and resolve all returned `errors`.
- Replace any `NaN` or `Infinity` chart values with finite numbers.
- If a deck passes `validate_presentation` and still fails in `render_presentation` with a render error, report the `request_id` and `error_code` as a parity bug.

---

## 5. "The equation looks wrong."

### Likely Cause
LectureForge Phase 1 renders equations using Unicode conversion with an honest fallback (`features.equations: "unicode-with-fallback"` in `get_server_info`). Complex LaTeX commands (such as matrices, `\mathbf`, or `\int` with complex limits) cannot be represented in plain Unicode.

### How to Diagnose
- Check `warnings` in the response or `manifest.json` for `code: "equation-fallback"`. The warning names the unsupported LaTeX command(s).
- Inspect the equation shape's alt text or the `equations/` directory in the version output — the original `.tex` source is preserved there.

### How to Fix
- Simplify the LaTeX expression to supported symbols where possible, or
- Open the `.pptx` in PowerPoint and replace the fallback equation box with a native PowerPoint equation using the preserved `.tex` source from `equations/` or the shape's alt text.

---

## 6. "Fonts look different."

### Likely Cause
The default theme specifies `Aptos` (and `Cambria Math` for equations). Systems without Microsoft Office fonts (such as Linux, older macOS installations, or LibreOffice) substitute another font with different character widths, which can also change line wrapping.

### How to Diagnose
- Open the presentation on a machine with Microsoft Office installed vs. LibreOffice or Keynote.
- Check the `theme.font_family` field in `lecture.json`.

### How to Fix
- Set `presentation.theme.font_family` in your Presentation IR to a font installed on your target presentation machine (for example, `Calibri`, `Arial`, or `Liberation Sans`).
- Re-render a new version of the deck.

---

## 7. "My edits are gone."

### Likely Cause
LectureForge creates a new immutable version (`v1`, `v2`, `v3`, ...) from the complete Presentation IR on every `render_presentation` call. Manual edits made directly inside an earlier `.pptx` file in PowerPoint are not automatically imported back into the IR.

### How to Diagnose
- Call `list_versions(project_id)` to see every immutable version that was rendered.
- Compare `v1` and `v2` using `get_presentation_ir(project_id, version="v1")` vs `"v2"`.

### How to Fix
- Your previous `.pptx` version is never overwritten. Retrieve it with `get_artifact(project_id, artifact="powerpoint", version="v1")` (or the relevant version number).
- Make structural/content revisions through the model first, and apply final manual PowerPoint tweaks only after the last rendered version.

---

## 8. "I get 401 Unauthorized."

### Likely Cause
In remote HTTP mode, the OAuth/OIDC JWT access token failed verification due to a mismatched audience, issuer, signing key/JWKS, missing required scope, or expired token.

### How to Diagnose
Search the server's **stderr** logs for `"event":"auth_failed"`. Each rejected request logs a safe `error_code` (never the token or username):
- `auth-token-expired`: Token `exp` claim is in the past.
- `auth-invalid-audience`: Token `aud` does not match `LECTUREFORGE_AUTH_AUDIENCE`.
- `auth-invalid-issuer`: Token `iss` does not match `LECTUREFORGE_AUTH_ISSUER`.
- `auth-insufficient-scope`: Token is missing one or more scopes in `LECTUREFORGE_AUTH_SCOPES` (default `lectureforge:use`).
- `auth-invalid-signature` / `auth-invalid-algorithm`: Signing key mismatch or disallowed algorithm (only asymmetric algorithms like `RS256`, `ES256`, `EdDSA` are allowed).
- `auth-jwks-error` / `auth-jwks-unreachable`: Server could not fetch or match keys from `LECTUREFORGE_AUTH_JWKS_URL`.
- `auth-missing-claim` / `auth-missing-subject`: Token lacks `exp` or non-empty `sub`.

### How to Fix
- Verify `LECTUREFORGE_PUBLIC_URL` (must be HTTPS and end with `/mcp`), `LECTUREFORGE_AUTH_ISSUER`, `LECTUREFORGE_AUTH_JWKS_URL`, `LECTUREFORGE_AUTH_AUDIENCE`, and `LECTUREFORGE_AUTH_SCOPES`.
- Refresh your access token and confirm the identity provider includes the required scope and audience.

---

## 9. "The server is slow or busy."

### Likely Cause
- Another render is already holding the write lock, or a render exceeded the configured timeout (`LECTUREFORGE_RENDER_TIMEOUT_SECONDS`), returning `service-busy` or `render-timeout`.
- A deck exceeded configured resource limits (for example, more than 100 slides or maximum IR bytes), returning `limit-exceeded`.

### How to Diagnose
- Check the `error_code` in the response: `service-busy`, `render-timeout`, or `limit-exceeded`.
- Inspect `duration_ms` and `outcome` in stderr logs for the `request_id`.
- Call `get_server_info` or read `lectureforge://limits` to check active limits.

### How to Fix
- For `service-busy`: Wait a few seconds and retry the request (follow `retry_after_seconds` if provided).
- For `render-timeout`: Reduce deck size/complexity or increase `LECTUREFORGE_RENDER_TIMEOUT_SECONDS` if running locally.
- For `limit-exceeded`: Reduce slide count (max 100 by default) or delete old unused versions/projects with `delete_version` / `delete_project`.

---

## 10. "Stale revision."

### Likely Cause
You called `render_presentation` with `expected_base_version` set to an older version (for example `v1`), while the project's `current_version` is already newer (for example `v2`). This optimistic concurrency check prevents accidentally overwriting someone else's or an earlier revision.

### How to Diagnose
- Check the error response: `code: "stale-revision"` with the expected version and actual `current_version`.

### How to Fix
1. Call `get_project(project_id)` to confirm the latest `current_version`.
2. Call `get_presentation_ir(project_id, version="latest")` to fetch the latest IR.
3. Re-apply your edits to the latest IR, validate it, and call `render_presentation` with `expected_base_version` set to the latest `current_version`.
