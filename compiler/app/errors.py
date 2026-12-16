"""Centralized stable error and warning code registry for LectureForge."""
from __future__ import annotations

import difflib
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from .limits import MAX_ISSUES


@dataclass(frozen=True)
class ValidationIssue:
    """Structured validation or rendering issue (error or warning)."""

    code: str
    severity: str
    message: str
    slide_id: str | None = None
    path: str = ""
    suggestion: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "slide_id": self.slide_id,
            "path": self.path,
            "message": self.message,
            "suggestion": self.suggestion,
        }


@dataclass(frozen=True)
class ErrorCodeSpec:
    """Metadata for a stable LectureForge error or warning code."""

    code: str
    severity: str  # "error" or "warning"
    category: str  # "validation", "render", "service", "auth"
    summary: str
    cause: str
    fix: str


ERROR_CATALOG: dict[str, ErrorCodeSpec] = {
    # Validation errors
    "invalid-ir": ErrorCodeSpec(
        code="invalid-ir",
        severity="error",
        category="validation",
        summary="The presentation IR has a structural error.",
        cause="The top-level input is not a JSON object or cannot be parsed as a Presentation IR.",
        fix="Supply a valid JSON object matching lectureforge://schema/presentation.",
    ),
    "missing-field": ErrorCodeSpec(
        code="missing-field",
        severity="error",
        category="validation",
        summary="A required field is missing or empty.",
        cause="A required IR property (such as presentation.title, slide.id, or a slide-type required field) was omitted or blank.",
        fix="Add the missing field with a non-empty value at the reported JSON Pointer path.",
    ),
    "invalid-type": ErrorCodeSpec(
        code="invalid-type",
        severity="error",
        category="validation",
        summary="A field has an unexpected JSON type.",
        cause="A property was supplied with the wrong type (for example, theme as a string, slide_count as a string, or bullets as a non-list).",
        fix="Provide the expected JSON type as documented in lectureforge://schema/presentation.",
    ),
    "invalid-value": ErrorCodeSpec(
        code="invalid-value",
        severity="error",
        category="validation",
        summary="A field value violates format or domain constraints.",
        cause="A value failed pattern, enum, or range validation (for example, an invalid hex color, unsupported slide type, unsupported aspect ratio, or slide ID containing spaces).",
        fix="Update the value to match the allowed format or enum values.",
    ),
    "duplicate-slide-id": ErrorCodeSpec(
        code="duplicate-slide-id",
        severity="error",
        category="validation",
        summary="Two or more slides share the same slide ID.",
        cause="Multiple entries in slides use an identical id string.",
        fix="Assign a unique id matching ^[A-Za-z0-9_-]+$ to every slide.",
    ),
    "slide-count-mismatch": ErrorCodeSpec(
        code="slide-count-mismatch",
        severity="error",
        category="validation",
        summary="presentation.slide_count does not match the number of slides.",
        cause="The integer value of presentation.slide_count differs from len(slides).",
        fix="Set presentation.slide_count to the exact number of items in slides.",
    ),
    "missing-source": ErrorCodeSpec(
        code="missing-source",
        severity="error",
        category="validation",
        summary="A slide references a source ID not present in sources.",
        cause="One or more entries in slide.sources do not exist as keys in the top-level sources object.",
        fix="Define each referenced source ID in the top-level sources object or remove the invalid reference.",
    ),
    "missing-chart-source": ErrorCodeSpec(
        code="missing-chart-source",
        severity="error",
        category="validation",
        summary="A chart slide has neither a source nor an illustrative/synthetic note.",
        cause="Chart slides must cite a source in sources or explicitly state in notes that the values are illustrative or synthetic.",
        fix="Add a source ID to slide.sources or include 'illustrative' or 'synthetic' in slide.notes.",
    ),
    "invalid-slide-order": ErrorCodeSpec(
        code="invalid-slide-order",
        severity="error",
        category="validation",
        summary="The deck opening or closing slide type is invalid.",
        cause="The first slide must be of type 'title' and the final slide must be of type 'summary' or 'exercise'.",
        fix="Ensure slides[0].type is 'title' and slides[-1].type is 'summary' or 'exercise'.",
    ),
    "capacity-exceeded": ErrorCodeSpec(
        code="capacity-exceeded",
        severity="error",
        category="validation",
        summary="A slide exceeds the item capacity of its layout.",
        cause="The slide contains more items than its layout can draw without dropping content (for example, more than 4 summary items, 5 process steps, 4 concept side items, or 1 equation).",
        fix="Reduce the number of items to fit the limit in lectureforge://limits, or split the content across multiple slides.",
    ),
    "limit-exceeded": ErrorCodeSpec(
        code="limit-exceeded",
        severity="error",
        category="validation",
        summary="A deck or request exceeds a hard server limit.",
        cause="The presentation exceeds a configured bound such as max slides (100), max IR byte size, text length, or project/version quotas.",
        fix="Reduce the deck size or text length to stay within the bounds in lectureforge://limits.",
    ),
    "non-finite-number": ErrorCodeSpec(
        code="non-finite-number",
        severity="error",
        category="validation",
        summary="A numeric chart value is NaN or infinite.",
        cause="A chart series contains NaN, Infinity, or -Infinity, which cannot be written to PowerPoint charts.",
        fix="Replace non-finite values with finite numbers.",
    ),
    "unsupported-schema-version": ErrorCodeSpec(
        code="unsupported-schema-version",
        severity="error",
        category="validation",
        summary="The supplied schema_version is not supported.",
        cause="The IR specifies a schema_version other than the supported integer version (1).",
        fix="Set schema_version to 1 or omit it to use the default version 1.",
    ),
    "unknown-field": ErrorCodeSpec(
        code="unknown-field",
        severity="error",
        category="validation",
        summary="An unrecognized field was supplied in the IR.",
        cause="The IR contains a property name that is not part of the Presentation IR schema (for example, 'speaker_notes' instead of 'notes'). Promoted from warning to error in release 0.5.",
        fix="Rename the field to the suggested schema property or remove it.",
    ),
    "text-overflow": ErrorCodeSpec(
        code="text-overflow",
        severity="error",
        category="validation",
        summary="Estimated text height exceeds 100% of the target box height.",
        cause="The text content is estimated to overflow its layout box based on deterministic Pillow font metrics.",
        fix="Shorten the text, reduce the number of items, or split the slide.",
    ),
    "off-canvas": ErrorCodeSpec(
        code="off-canvas",
        severity="error",
        category="render",
        summary="A rendered shape extends outside the slide canvas.",
        cause="A shape's coordinates fall outside the slide width or height.",
        fix="Report this issue with the request_id; check aspect_ratio and slide content.",
    ),
    "validation-internal-error": ErrorCodeSpec(
        code="validation-internal-error",
        severity="error",
        category="validation",
        summary="An unexpected internal error occurred during validation.",
        cause="An unhandled exception was caught by the validator safety net.",
        fix="Check the IR structure and report the request_id if the error persists.",
    ),
    # Validation & Render warnings
    "text-overflow-risk": ErrorCodeSpec(
        code="text-overflow-risk",
        severity="warning",
        category="validation",
        summary="Estimated text height exceeds 90% of the target box height.",
        cause="The text content is close to filling its layout box (90% to 100% estimated height) and may overflow if rendered with a wider font.",
        fix="Trim a few words or split the content to leave comfortable breathing room.",
    ),
    "low-contrast": ErrorCodeSpec(
        code="low-contrast",
        severity="warning",
        category="validation",
        summary="A theme color pair fails WCAG contrast thresholds.",
        cause="A user-supplied theme color pair has a contrast ratio below 4.5:1 for normal text or 3.0:1 for large text.",
        fix="Adjust the theme foreground or background hex colors to meet WCAG AA contrast.",
    ),
    "long-title": ErrorCodeSpec(
        code="long-title",
        severity="warning",
        category="validation",
        summary="Slide title exceeds 72 characters and may wrap.",
        cause="The slide title length is greater than the recommended 72-character single-line budget.",
        fix="Shorten the slide title to 72 characters or fewer.",
    ),
    "dense-bullets": ErrorCodeSpec(
        code="dense-bullets",
        severity="warning",
        category="validation",
        summary="Slide has more than 6 bullets.",
        cause="A slide contains more than 6 bullet points, which can crowd the layout.",
        fix="Trim to 6 or fewer bullets or split the content across two slides.",
    ),
    "equation-fallback": ErrorCodeSpec(
        code="equation-fallback",
        severity="warning",
        category="render",
        summary="Equation contains unsupported LaTeX commands and was rendered as plain LaTeX source.",
        cause="The Unicode equation converter encountered one or more LaTeX commands it cannot convert cleanly.",
        fix="Simplify the LaTeX expression to supported commands or inspect the styled LaTeX box in the output.",
    ),
    # Service / Runtime errors
    "stale-revision": ErrorCodeSpec(
        code="stale-revision",
        severity="error",
        category="service",
        summary="The expected_base_version does not match the project's current version.",
        cause="Another render advanced the project version after the caller last read it.",
        fix="Fetch the latest IR with get_presentation_ir, reapply changes, and retry with the current version.",
    ),
    "project-not-found": ErrorCodeSpec(
        code="project-not-found",
        severity="error",
        category="service",
        summary="The requested project ID was not found.",
        cause="No project exists with the given project_id in the current storage root.",
        fix="Verify the project_id using list_projects.",
    ),
    "version-not-found": ErrorCodeSpec(
        code="version-not-found",
        severity="error",
        category="service",
        summary="The requested project version was not found.",
        cause="The specified version does not exist or the project has no rendered versions.",
        fix="Check available versions with list_versions.",
    ),
    "artifact-not-found": ErrorCodeSpec(
        code="artifact-not-found",
        severity="error",
        category="service",
        summary="The requested artifact file was not found.",
        cause="The artifact name is missing for the given project and version.",
        fix="Verify the version and artifact name with get_project.",
    ),
    "invalid-identifier": ErrorCodeSpec(
        code="invalid-identifier",
        severity="error",
        category="service",
        summary="An identifier failed format validation.",
        cause="A project_id, version, artifact name, or example name did not match the allowed safe pattern.",
        fix="Use a valid identifier returned by the server.",
    ),
    "rate-limited": ErrorCodeSpec(
        code="rate-limited",
        severity="error",
        category="service",
        summary="Caller exceeded the per-user rate limit.",
        cause="Too many requests (such as download link creations) were issued within the rate-limit window.",
        fix="Wait until the rate-limit window resets and retry.",
    ),
    "invalid-ttl": ErrorCodeSpec(
        code="invalid-ttl",
        severity="error",
        category="service",
        summary="Requested download link TTL is outside allowed bounds.",
        cause="ttl_seconds was less than 1 or greater than the maximum allowed 3600 seconds.",
        fix="Provide ttl_seconds between 1 and 3600 (default 600).",
    ),
    "download-not-configured": ErrorCodeSpec(
        code="download-not-configured",
        severity="error",
        category="service",
        summary="Short-lived download links are not configured on this server.",
        cause="The server does not have a download signing secret or base URL configured.",
        fix="Configure the download signing settings or read the artifact via MCP resource URI.",
    ),
    "invalid-operation": ErrorCodeSpec(
        code="invalid-operation",
        severity="error",
        category="service",
        summary="A slide revision operation is malformed or unsupported.",
        cause="An operation in revise_slides is missing required fields or specifies an unsupported op name.",
        fix="Use one of insert_after, replace, delete, move, or set_theme with valid parameters.",
    ),
    "duplicate-operation": ErrorCodeSpec(
        code="duplicate-operation",
        severity="error",
        category="service",
        summary="Conflicting or duplicate slide operations were supplied in one request.",
        cause="Multiple operations in revise_slides target the same slide_id in a conflicting way.",
        fix="Consolidate duplicate operations on the same slide_id into a single operation.",
    ),
    "slide-not-found": ErrorCodeSpec(
        code="slide-not-found",
        severity="error",
        category="service",
        summary="The referenced slide_id was not found in the presentation.",
        cause="A slide operation or preview request referenced a slide_id that does not exist in the target version.",
        fix="Inspect existing slide IDs via get_presentation_ir and retry with a valid slide_id.",
    ),
    "job-not-found": ErrorCodeSpec(
        code="job-not-found",
        severity="error",
        category="service",
        summary="The requested asynchronous render job was not found.",
        cause="No job exists with the given job_id, or the job expired from the in-memory registry.",
        fix="Verify the job_id returned by render_presentation(async_mode=True).",
    ),
    "preview-failed": ErrorCodeSpec(
        code="preview-failed",
        severity="error",
        category="render",
        summary="Visual slide preview generation failed.",
        cause="The preview backend failed to convert the presentation to PNG images.",
        fix="Check the preview backend configuration or retry with valid slide numbers.",
    ),
    "invalid-image": ErrorCodeSpec(
        code="invalid-image",
        severity="error",
        category="validation",
        summary="An image payload is invalid or missing required alt text.",
        cause="The image object has invalid base64 data, an unsupported mime_type, exceeds size limits, or lacks non-empty alt_text.",
        fix="Provide valid base64-encoded PNG/JPEG data, a supported mime_type, and descriptive alt_text.",
    ),
    "remote-url-disallowed": ErrorCodeSpec(
        code="remote-url-disallowed",
        severity="error",
        category="validation",
        summary="Remote HTTP/HTTPS URLs are disallowed for embedded images.",
        cause="An image field supplied an http:// or https:// URL, which is blocked by default to prevent SSRF.",
        fix="Provide the image inline using data_base64 and mime_type instead of a remote URL.",
    ),
    "unsupported-renderer-profile": ErrorCodeSpec(
        code="unsupported-renderer-profile",
        severity="error",
        category="render",
        summary="The requested renderer profile is not supported.",
        cause="renderer_profile was set to an unknown value.",
        fix="Use one of 'template_v2', 'structured_v1', or 'legacy_v1'.",
    ),
    "render-failed": ErrorCodeSpec(
        code="render-failed",
        severity="error",
        category="render",
        summary="Presentation rendering failed.",
        cause="An error occurred while generating the PowerPoint file or source bundle.",
        fix="Run validate_presentation first to check for IR issues, or report the request_id.",
    ),
    "render-timeout": ErrorCodeSpec(
        code="render-timeout",
        severity="error",
        category="render",
        summary="Presentation rendering timed out.",
        cause="Rendering exceeded the configured server timeout.",
        fix="Reduce the deck size or complexity and retry.",
    ),
    "service-busy": ErrorCodeSpec(
        code="service-busy",
        severity="error",
        category="service",
        summary="The server is temporarily busy.",
        cause="Another operation is holding the render slot.",
        fix="Wait briefly and retry the request.",
    ),
    "auth-error": ErrorCodeSpec(
        code="auth-error",
        severity="error",
        category="auth",
        summary="Authentication or authorization failed.",
        cause="The bearer token is missing, invalid, expired, or lacks required scopes.",
        fix="Obtain a valid token from the configured OIDC issuer with the required scope.",
    ),
    "internal-error": ErrorCodeSpec(
        code="internal-error",
        severity="error",
        category="service",
        summary="An unexpected server error occurred.",
        cause="An unhandled exception occurred while processing the tool call.",
        fix="Retry the request or contact support with the request_id.",
    ),
}

ALL_ERROR_CODES: frozenset[str] = frozenset(ERROR_CATALOG.keys())

# Curated alias map for common model field-name mistakes
_FIELD_ALIASES: dict[str, str] = {
    "speaker_notes": "notes",
    "speakernotes": "notes",
    "speakerNotes": "notes",
    "note": "notes",
    "slide_notes": "notes",
    "slide_title": "title",
    "heading": "title",
    "body": "content",
    "paragraphs": "content",
    "points": "bullets",
    "bullet_points": "bullets",
    "items": "bullets",
    "list": "bullets",
    "equation": "equations",
    "formula": "equations",
    "formulas": "equations",
    "latex": "equations",
    "step": "steps",
    "source": "sources",
    "citations": "sources",
    "references": "sources",
    "column": "columns",
    "cols": "columns",
    "question": "prompt",
    "exercise": "prompt",
    "solution": "answer",
    "aspectRatio": "aspect_ratio",
    "slideCount": "slide_count",
    "titleFont": "title_font",
    "bodyFont": "body_font",
    "schemaVersion": "schema_version",
    "includeReferencesSlide": "include_references_slide",
}


def json_pointer(*segments: str | int) -> str:
    """Build an RFC 6901 JSON Pointer string from path segments."""
    if not segments:
        return ""
    escaped = [str(seg).replace("~", "~0").replace("/", "~1") for seg in segments]
    return "/" + "/".join(escaped)


def suggest_field_name(unknown_key: str, valid_fields: Iterable[str]) -> str:
    """Suggest the nearest valid field name for an unknown field."""
    valid_set = set(valid_fields)
    alias = _FIELD_ALIASES.get(unknown_key) or _FIELD_ALIASES.get(unknown_key.lower())
    if alias and alias in valid_set:
        return f"Use '{alias}'."
    matches = difflib.get_close_matches(unknown_key, sorted(valid_set), n=1, cutoff=0.6)
    if matches:
        return f"Use '{matches[0]}'."
    return "Remove this field or move its content to a supported field."


def sort_and_cap_issues(
    issues: list[ValidationIssue],
    *,
    max_issues: int = MAX_ISSUES,
) -> list[ValidationIssue]:
    """Sort issues with errors before warnings (stable order) and cap at max_issues."""
    ordered = sorted(issues, key=lambda item: 0 if item.severity == "error" else 1)
    return ordered[:max_issues]


__all__ = [
    "ALL_ERROR_CODES",
    "ERROR_CATALOG",
    "ErrorCodeSpec",
    "ValidationIssue",
    "json_pointer",
    "sort_and_cap_issues",
    "suggest_field_name",
]
