# LectureForge Error and Warning Code Catalog

Every validation issue, service failure, download rejection, and authentication rejection in LectureForge uses a stable machine-readable code and is paired with a unique `request_id`.

For step-by-step diagnosis of common symptoms, see [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

---

## Validation Errors

| Code | Severity | Cause | Fix |
|---|---|---|---|
| `invalid-ir` | error | The top-level input is not a JSON object or cannot be parsed as a Presentation IR. | Supply a valid JSON object matching `lectureforge://schema/presentation`. |
| `missing-field` | error | A required IR property (such as `presentation.title`, `slide.id`, or a slide-type required field) was omitted or blank. | Add the missing field with a non-empty value at the reported JSON Pointer `path`. |
| `invalid-type` | error | A property was supplied with the wrong JSON type (for example, `theme` as a string, `slide_count` as a string, or `bullets` as a non-list). | Provide the expected JSON type as documented in `lectureforge://schema/presentation`. |
| `invalid-value` | error | A value failed pattern, enum, or range validation (for example, an invalid hex color, unsupported slide type, unsupported aspect ratio, or slide ID containing spaces). | Update the value to match the allowed format or enum values. |
| `unknown-field` | error | The IR contains a property name not in the Presentation IR schema (for example, `speaker_notes` instead of `notes`). Promoted from warning to error in release 0.5. | Rename the field to the suggested schema property or remove it. |
| `duplicate-slide-id` | error | Two or more entries in `slides` share the same `id` string. | Assign a unique `id` matching `^[A-Za-z0-9_-]+$` to every slide. |
| `slide-count-mismatch` | error | The integer value of `presentation.slide_count` differs from `len(slides)`. | Set `presentation.slide_count` to the exact number of items in `slides`. |
| `missing-source` | error | One or more entries in `slide.sources` do not exist as keys in the top-level `sources` object. | Define each referenced source ID in the top-level `sources` object or remove the invalid reference. |
| `missing-chart-source` | error | A `chart` slide has neither a source ID in `slide.sources` nor an explicit `illustrative` or `synthetic` note in `slide.notes`. | Add a source ID to `slide.sources` or include `illustrative` or `synthetic` in `slide.notes`. |
| `invalid-slide-order` | error | The first slide is not of type `title`, or the final slide is not of type `summary` or `exercise`. | Ensure `slides[0].type` is `title` and `slides[-1].type` is `summary` or `exercise`. |
| `capacity-exceeded` | error | A slide contains more items than its layout can draw without dropping content (for example, more than 4 `summary` items, 5 `process` steps, 4 `concept` side items, or 1 equation). | Reduce the number of items to fit the limit in `lectureforge://limits`, or split the content across multiple slides. |
| `limit-exceeded` | error | The presentation or request exceeds a configured hard bound such as max slides (100), max IR byte size (5 MiB), text length, max versions per project, or max projects per user. | Reduce the deck size or text length to stay within `lectureforge://limits`, or delete unused versions/projects. |
| `text-overflow` | error | Estimated text height exceeds 100% of the target box height in the Pillow fit estimator. | Shorten the text in the named slide box or split the content across two slides. |
| `non-finite-number` | error | A chart series contains `NaN`, `Infinity`, or `-Infinity`, which cannot be written to PowerPoint charts. | Replace non-finite values with finite numbers. |
| `invalid-image` | error | An `image` object is missing required `alt_text`, uses an unsupported MIME type, contains invalid base64 data, or exceeds `MAX_IMAGE_BYTES`. | Supply a valid PNG/JPEG/GIF/WebP base64 payload within size limits and include descriptive `alt_text`. |
| `remote-url-disallowed` | error | An `image` field contains a remote `http://` or `https://` URL, which the server blocks to prevent SSRF. | Embed the image as base64 data (`data_base64` + `mime_type`) with `alt_text` instead of a remote URL. |
| `unsupported-schema-version` | error | The IR specifies a `schema_version` other than the supported integer version (`1`). | Set `schema_version` to `1` or omit it to use the default version `1`. |
| `validation-internal-error` | error | An unexpected internal exception was caught by the validator safety net. | Check the IR structure and report the `request_id` if the error persists. |

---

## Validation and Render Warnings

| Code | Severity | Cause | Fix |
|---|---|---|---|
| `text-overflow-risk` | warning | Estimated text height exceeds 90% of the target box height and may overflow depending on installed fonts. | Trim text slightly or split the slide to leave comfortable visual margin. |
| `low-contrast` | warning | A user-supplied theme color pair fails WCAG contrast thresholds (4.5:1 for normal text or 3.0:1 for large text). | Adjust foreground or background hex colors in `theme` to meet WCAG contrast ratios. |
| `long-title` | warning | A slide title exceeds 72 characters and may wrap or shrink. | Shorten the slide title to 72 characters or fewer. |
| `dense-bullets` | warning | A slide contains more than 6 bullet points, which can crowd the layout. | Trim to 6 or fewer bullets or split the content across two slides. |
| `equation-fallback` | warning | The Unicode equation converter encountered one or more unsupported LaTeX commands and rendered the formula as plain LaTeX source in a styled fallback box (with alt text). | Simplify the LaTeX expression to supported commands or edit the equation in PowerPoint using the preserved `.tex` source. |

---

## Render Errors

| Code | Severity | Cause | Fix |
|---|---|---|---|
| `off-canvas` | error | A rendered shape's coordinates fall outside the slide width or height. | Check `theme.aspect_ratio` and slide content, and report the `request_id` if reproducible. |
| `render-failed` | error | An error occurred while generating the PowerPoint file or source bundle. | Run `validate_presentation` first to check for IR issues, or report the `request_id`. |
| `render-timeout` | error | Rendering exceeded the configured timeout (`LECTUREFORGE_RENDER_TIMEOUT_SECONDS`, default 60 seconds). | Reduce deck size or complexity and retry, or raise `LECTUREFORGE_RENDER_TIMEOUT_SECONDS` for local runs. |
| `preview-failed` | error | Visual preview rendering failed for the requested project version. | Verify the rendered PPTX artifact exists and retry `preview_presentation`. |
| `unsupported-renderer-profile` | error | The requested `renderer_profile` is not supported (valid values: `template_v2`, `structured_v1`, `legacy_v1`). | Pass a supported `renderer_profile` or omit it to use the default `template_v2`. |

---

## Service, Storage, and Download Errors

| Code | Severity | Cause | Fix |
|---|---|---|---|
| `stale-revision` | error | The supplied `expected_base_version` does not match the project's `current_version` (or was supplied for a new project). | Call `get_project` and `get_presentation_ir`, reapply changes on the latest version, and retry with the current version. |
| `invalid-operation` | error | A `revise_slides` operation is missing required fields, uses an unknown operation name, or has invalid parameters. | Use one of `insert_after`, `replace`, `delete`, `move`, or `set_theme` with valid `slide_id` and payload fields. |
| `duplicate-operation` | error | Two or more operations in a single `revise_slides` call target the same `slide_id` in a conflicting way, insert a duplicate `slide_id`, or repeat `set_theme`. | Combine or deduplicate conflicting operations so each slide is targeted cleanly. |
| `slide-not-found` | error | A `revise_slides` operation referenced a `slide_id` or `after_slide_id` that does not exist in the base version. | Inspect existing slide IDs with `get_presentation_ir` and retry with a valid `slide_id`. |
| `job-not-found` | error | The requested `job_id` does not exist in the server's job history or belongs to another tenant. | Verify the `job_id` returned by `render_presentation` or `preview_presentation` with `async_mode=True`. |
| `project-not-found` | error | No project exists with the given `project_id` in the current storage root. | Verify the `project_id` using `list_projects`. |
| `version-not-found` | error | The specified version does not exist or the project has no rendered versions. | Check available versions with `list_versions`. |
| `artifact-not-found` | error | The requested artifact file is missing for the given project and version. | Verify the version and artifact name with `get_project`. |
| `invalid-identifier` | error | A `project_id`, `version`, `artifact` name, or example name failed safe-pattern validation. | Use a valid identifier returned by the server (`proj_<24 hex>`, `v<positive int>`, or a supported artifact name). |
| `invalid-ttl` | error | `ttl_seconds` passed to `get_download_link` is not an integer within `[1, 3600]`. | Pass an integer between `1` and `3600` seconds (default `600`). |
| `rate-limited` | error | The caller exceeded the per-user download link rate limit (`LECTUREFORGE_DOWNLOAD_RATE_LIMIT`). | Wait for `retry_after_seconds` and retry the request. |
| `download-not-configured` | error | Signed download link generation is unavailable in the current server configuration. | Configure signed download support or read the artifact via `resource_uri`. |
| `download-expired` | error | The signed download token passed to `/download/{token}` has expired (HTTP `410 Gone`). | Call `get_download_link` to obtain a fresh short-lived link. |
| `download-invalid` | error | The signed download token passed to `/download/{token}` is malformed or failed HMAC signature verification (HTTP `403 Forbidden`). | Use the exact unmodified URL returned by `get_download_link`. |
| `service-busy` | error | Another write or render operation is currently holding the service lock. | Wait briefly (follow `retry_after_seconds` if provided) and retry the request. |
| `internal-error` | error | An unexpected unhandled exception occurred while processing the MCP tool call. | Retry the request or contact support with the `request_id`. |

---

## Authentication Errors (Remote HTTP Mode)

In remote HTTP mode, rejected bearer tokens return HTTP `401 Unauthorized` and write a structured `auth_failed` record to `stderr` containing one of the codes below (never the token or username).

| Code | Severity | Cause | Fix |
|---|---|---|---|
| `auth-error` | error | Authentication or authorization failed (for example, missing stable issuer/subject on the access token). | Obtain a valid bearer token from the configured OIDC issuer with the required scope. |
| `auth-token-expired` | error | The JWT `exp` claim is in the past (beyond the 30-second leeway). | Refresh the access token from your identity provider and retry. |
| `auth-invalid-audience` | error | The JWT `aud` claim does not match `LECTUREFORGE_AUTH_AUDIENCE`. | Request a token whose audience matches `LECTUREFORGE_AUTH_AUDIENCE`. |
| `auth-invalid-issuer` | error | The JWT `iss` claim does not match `LECTUREFORGE_AUTH_ISSUER`. | Authenticate against the configured OIDC issuer. |
| `auth-invalid-signature` | error | The JWT signature failed verification against the JWKS public key. | Verify the signing key and JWKS configuration (`LECTUREFORGE_AUTH_JWKS_URL`). |
| `auth-invalid-algorithm` | error | The JWT header algorithm is not in `LECTUREFORGE_AUTH_ALGORITHMS` (only asymmetric algorithms such as `RS256`, `ES256`, `EdDSA` are allowed). | Issue tokens signed with an allowed asymmetric algorithm. |
| `auth-missing-claim` | error | A required JWT claim (`exp` or `sub`) is missing. | Ensure the identity provider includes both `exp` and `sub` claims in access tokens. |
| `auth-missing-subject` | error | The JWT `sub` claim is blank or whitespace-only. | Configure the identity provider to emit a non-empty `sub` claim. |
| `auth-insufficient-scope` | error | The token does not contain all scopes listed in `LECTUREFORGE_AUTH_SCOPES` (default `lectureforge:use`). | Request the required scope(s) during OAuth authorization. |
| `auth-jwks-error` | error | PyJWKClient could not resolve a matching signing key from `LECTUREFORGE_AUTH_JWKS_URL`. | Verify `LECTUREFORGE_AUTH_JWKS_URL` serves valid JWKS containing the token's `kid`. |
| `auth-jwks-unreachable` | error | Network or I/O error while fetching `LECTUREFORGE_AUTH_JWKS_URL`. | Confirm outbound HTTPS connectivity from the server to the JWKS endpoint. |
| `auth-invalid-token` | error | The bearer token is malformed or could not be decoded as a JWT. | Send a well-formed JWT access token in the `Authorization: Bearer <token>` header. |
