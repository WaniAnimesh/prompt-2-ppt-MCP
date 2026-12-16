from __future__ import annotations

import base64
import binascii
import json
import math
import re
from typing import Any

from ..errors import (
    ValidationIssue,
    json_pointer,
    sort_and_cap_issues,
    suggest_field_name,
)
from ..limits import (
    CALLOUT_FIELDS,
    CHART_FIELDS,
    CHART_SERIES_FIELDS,
    CODE_FIELDS,
    COLUMN_FIELDS,
    IMAGE_FIELDS,
    LIMITS_URI,
    MAX_AGENDA_ITEMS,
    MAX_BULLET_CHARS,
    MAX_CODE_CHARS,
    MAX_EQUATION_LATEX_CHARS,
    MAX_IMAGE_BYTES,
    MAX_IR_BYTES,
    MAX_ISSUES,
    MAX_NOTES_CHARS,
    MAX_SLIDES,
    MAX_SOURCE_TITLE_CHARS,
    MAX_SUBTITLE_CHARS,
    MAX_TABLE_COLS,
    MAX_TABLE_ROWS,
    MAX_TEXT_FIELD_CHARS,
    MAX_TITLE_CHARS,
    MIN_SLIDES,
    PRESENTATION_FIELDS,
    ROOT_FIELDS,
    SCHEMA_VERSION,
    SLIDE_CAPACITIES,
    SLIDE_FIELDS,
    SUPPORTED_ASPECT_RATIOS,
    SUPPORTED_CHART_TYPES,
    SUPPORTED_IMAGE_MIME_TYPES,
    SUPPORTED_SLIDE_TYPES,
    TABLE_FIELDS,
    THEME_FIELDS,
    WARN_BULLETS_COUNT,
    WARN_TITLE_CHARS,
)
from ..models import CALLOUT_TONES, HEX_COLOR_PATTERN, REMOTE_URL_RE, SLIDE_ID_PATTERN, PresentationSpec
from ..omml import find_unsupported_omml_commands

_THEME_COLOR_FIELDS = ("background", "surface", "primary", "accent", "secondary", "text", "muted")
_SUPPORTED_SLIDE_SET = set(SUPPORTED_SLIDE_TYPES)

LATEX_REPLACEMENTS: dict[str, str] = {
    r"\theta": "θ",
    r"\eta": "η",
    r"\alpha": "α",
    r"\beta": "β",
    r"\gamma": "γ",
    r"\nabla": "∇",
    r"\partial": "∂",
    r"\sum": "Σ",
    r"\infty": "∞",
    r"\rightarrow": "→",
    r"\leq": "≤",
    r"\geq": "≥",
    r"\times": "×",
    r"\cdot": "·",
    r"\hat y": "ŷ",
}
SUBSCRIPT = str.maketrans("0123456789+-=()tni", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₜₙᵢ")
SUPERSCRIPT = str.maketrans("0123456789+-=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿ")
_LATEX_CMD_RE = re.compile(r"\\[A-Za-z]+")


def _apply_latex_unicode(latex: str) -> str:
    value = latex.replace("$", "")
    for source in sorted(LATEX_REPLACEMENTS, key=len, reverse=True):
        target = LATEX_REPLACEMENTS[source]
        value = re.sub(re.escape(source) + r"(?![A-Za-z])", target, value)
    value = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", value)
    value = re.sub(r"\^\{([^{}]+)\}", lambda match: match.group(1).translate(SUPERSCRIPT), value)
    value = re.sub(r"_\{([^{}]+)\}", lambda match: match.group(1).translate(SUBSCRIPT), value)
    value = re.sub(r"\^([0-9n])", lambda match: match.group(1).translate(SUPERSCRIPT), value)
    value = re.sub(r"_([0-9tni])", lambda match: match.group(1).translate(SUBSCRIPT), value)
    value = value.replace("\\,", " ").replace("\\ ", " ")
    return value


def find_unsupported_latex_commands(latex: str) -> list[str]:
    """Return a deduplicated list of unsupported LaTeX commands remaining after conversion."""
    converted = _apply_latex_unicode(latex)
    seen: list[str] = []
    for match in _LATEX_CMD_RE.findall(converted):
        if match not in seen:
            seen.append(match)
    if "\\\\" in converted and "\\\\" not in seen:
        seen.append("\\\\")
    return seen


def convert_latex(latex: str) -> tuple[str, list[str]]:
    """Convert LaTeX to Unicode display text, or fall back honestly to plain LaTeX source.

    Returns ``(display_text, unsupported_commands)``. When ``unsupported_commands`` is
    non-empty, ``display_text`` is the clean plain LaTeX source rather than mixed raw output.
    """
    unsupported = find_unsupported_latex_commands(latex)
    if unsupported:
        return latex.strip(), unsupported
    return _apply_latex_unicode(latex), []


def latex_to_display(latex: str) -> str:
    """Return Unicode display text for supported LaTeX, or plain LaTeX source on fallback."""
    display_text, _ = convert_latex(latex)
    return display_text


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_unknown_fields(
    obj: dict[str, Any],
    valid_fields: frozenset[str],
    base_segments: tuple[str | int, ...],
    issues: list[ValidationIssue],
    slide_id: str | None = None,
) -> None:
    for key in obj:
        if key not in valid_fields:
            issues.append(
                ValidationIssue(
                    code="unknown-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer(*base_segments, key),
                    message=f"The field '{key}' is not in the schema.",
                    suggestion=suggest_field_name(str(key), valid_fields),
                )
            )


def _validate_theme(raw_theme: Any, issues: list[ValidationIssue]) -> None:
    if raw_theme is None:
        return
    if not isinstance(raw_theme, dict):
        issues.append(
            ValidationIssue(
                code="invalid-type",
                severity="error",
                path="/theme",
                message=f"theme must be an object, got {type(raw_theme).__name__}.",
                suggestion="Provide theme as an object with optional keys such as aspect_ratio, primary, and accent.",
            )
        )
        return

    _check_unknown_fields(raw_theme, THEME_FIELDS, ("theme",), issues)

    if "aspect_ratio" in raw_theme:
        ar = raw_theme["aspect_ratio"]
        if not isinstance(ar, str):
            issues.append(
                ValidationIssue(
                    code="invalid-type",
                    severity="error",
                    path="/theme/aspect_ratio",
                    message=f"theme.aspect_ratio must be a string, got {type(ar).__name__}.",
                    suggestion="Use '16:9' or '4:3'.",
                )
            )
        elif ar not in SUPPORTED_ASPECT_RATIOS:
            issues.append(
                ValidationIssue(
                    code="invalid-value",
                    severity="error",
                    path="/theme/aspect_ratio",
                    message=f"theme.aspect_ratio '{ar}' is unsupported.",
                    suggestion="Use '16:9' or '4:3'.",
                )
            )

    for color_name in _THEME_COLOR_FIELDS:
        if color_name in raw_theme:
            val = raw_theme[color_name]
            if not isinstance(val, str):
                issues.append(
                    ValidationIssue(
                        code="invalid-type",
                        severity="error",
                        path=json_pointer("theme", color_name),
                        message=f"theme.{color_name} must be a six-digit hex color string.",
                        suggestion="Provide a hex color such as '#17324D'.",
                    )
                )
            elif not HEX_COLOR_PATTERN.fullmatch(val.strip()):
                issues.append(
                    ValidationIssue(
                        code="invalid-value",
                        severity="error",
                        path=json_pointer("theme", color_name),
                        message=f"theme.{color_name} '{val}' is not a valid six-digit hex color.",
                        suggestion="Provide a six-digit hex color such as '#17324D'.",
                    )
                )

    for font_name in ("title_font", "body_font"):
        if font_name in raw_theme:
            val = raw_theme[font_name]
            if not isinstance(val, str) or not val.strip():
                issues.append(
                    ValidationIssue(
                        code="invalid-type" if not isinstance(val, str) else "invalid-value",
                        severity="error",
                        path=json_pointer("theme", font_name),
                        message=f"theme.{font_name} must be a non-empty string.",
                        suggestion="Provide a font family name such as 'Aptos'.",
                    )
                )


def _validate_sources(raw_sources: Any, issues: list[ValidationIssue]) -> set[str]:
    valid_source_ids: set[str] = set()
    if raw_sources is None:
        return valid_source_ids
    if not isinstance(raw_sources, dict):
        issues.append(
            ValidationIssue(
                code="invalid-type",
                severity="error",
                path="/sources",
                message=f"sources must be an object keyed by source id, got {type(raw_sources).__name__}.",
                suggestion="Provide sources as a JSON object mapping source IDs to source objects.",
            )
        )
        return valid_source_ids

    for source_id, source in raw_sources.items():
        if not isinstance(source_id, str) or not source_id.strip():
            issues.append(
                ValidationIssue(
                    code="invalid-value",
                    severity="error",
                    path=json_pointer("sources", str(source_id)),
                    message="Source IDs must be non-empty strings.",
                    suggestion="Use a non-empty key such as 'src_001'.",
                )
            )
            continue
        if not isinstance(source, dict):
            issues.append(
                ValidationIssue(
                    code="invalid-type",
                    severity="error",
                    path=json_pointer("sources", source_id),
                    message=f"Source '{source_id}' must be an object.",
                    suggestion="Provide an object with at least a non-empty 'title' field.",
                )
            )
            continue
        valid_source_ids.add(source_id)
        title = source.get("title")
        if not isinstance(title, str) or not title.strip():
            issues.append(
                ValidationIssue(
                    code="missing-field" if title is None or title == "" else "invalid-type",
                    severity="error",
                    path=json_pointer("sources", source_id, "title"),
                    message=f"Source '{source_id}' requires a non-empty string title.",
                    suggestion="Add a non-empty 'title' string to this source.",
                )
            )
        elif len(title) > MAX_SOURCE_TITLE_CHARS:
            issues.append(
                ValidationIssue(
                    code="limit-exceeded",
                    severity="error",
                    path=json_pointer("sources", source_id, "title"),
                    message=f"Source '{source_id}' title exceeds {MAX_SOURCE_TITLE_CHARS} characters.",
                    suggestion=f"Shorten the source title to at most {MAX_SOURCE_TITLE_CHARS} characters.",
                )
            )
    return valid_source_ids


def _validate_slide(
    raw_slide: Any,
    index: int,
    seen_ids: set[str],
    known_sources: set[str] | None,
    issues: list[ValidationIssue],
) -> None:
    if not isinstance(raw_slide, dict):
        issues.append(
            ValidationIssue(
                code="invalid-type",
                severity="error",
                path=json_pointer("slides", index),
                message=f"slides[{index}] must be an object, got {type(raw_slide).__name__}.",
                suggestion="Provide each slide as a JSON object with id, type, and title.",
            )
        )
        return

    raw_id = raw_slide.get("id")
    slide_id: str | None = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else None

    # Unknown fields on slide (warning in 0.4)
    _check_unknown_fields(raw_slide, SLIDE_FIELDS, ("slides", index), issues, slide_id=slide_id)

    # id
    if raw_id is None or (isinstance(raw_id, str) and not raw_id.strip()):
        issues.append(
            ValidationIssue(
                code="missing-field",
                severity="error",
                slide_id=slide_id,
                path=json_pointer("slides", index, "id"),
                message=f"slides[{index}].id is required.",
                suggestion=f"Set id to a unique identifier such as 'slide_{index + 1:03d}'.",
            )
        )
    elif not isinstance(raw_id, str):
        issues.append(
            ValidationIssue(
                code="invalid-type",
                severity="error",
                slide_id=None,
                path=json_pointer("slides", index, "id"),
                message=f"slides[{index}].id must be a string, got {type(raw_id).__name__}.",
                suggestion=f"Set id to a string such as 'slide_{index + 1:03d}'.",
            )
        )
    else:
        if not SLIDE_ID_PATTERN.fullmatch(raw_id):
            issues.append(
                ValidationIssue(
                    code="invalid-value",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "id"),
                    message=f"slides[{index}].id '{raw_id}' contains invalid characters; only letters, digits, underscores, and hyphens are allowed.",
                    suggestion=f"Replace invalid characters (for example '{re.sub(r'[^A-Za-z0-9_-]+', '_', raw_id.strip()) or f'slide_{index + 1:03d}'}').",
                )
            )
        elif raw_id in seen_ids:
            issues.append(
                ValidationIssue(
                    code="duplicate-slide-id",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "id"),
                    message=f"Duplicate slide id '{raw_id}'.",
                    suggestion="Assign a unique id to every slide.",
                )
            )
        else:
            seen_ids.add(raw_id)

    # type
    raw_type = raw_slide.get("type")
    slide_type: str | None = None
    if raw_type is None or (isinstance(raw_type, str) and not raw_type.strip()):
        issues.append(
            ValidationIssue(
                code="missing-field",
                severity="error",
                slide_id=slide_id,
                path=json_pointer("slides", index, "type"),
                message=f"slides[{index}].type is required.",
                suggestion=f"Use one of: {', '.join(SUPPORTED_SLIDE_TYPES)}.",
            )
        )
    elif not isinstance(raw_type, str):
        issues.append(
            ValidationIssue(
                code="invalid-type",
                severity="error",
                slide_id=slide_id,
                path=json_pointer("slides", index, "type"),
                message=f"slides[{index}].type must be a string, got {type(raw_type).__name__}.",
                suggestion=f"Use one of: {', '.join(SUPPORTED_SLIDE_TYPES)}.",
            )
        )
    elif raw_type.strip() not in _SUPPORTED_SLIDE_SET:
        issues.append(
            ValidationIssue(
                code="invalid-value",
                severity="error",
                slide_id=slide_id,
                path=json_pointer("slides", index, "type"),
                message=f"slides[{index}].type '{raw_type}' is unsupported.",
                suggestion=suggest_field_name(raw_type.strip(), _SUPPORTED_SLIDE_SET)
                if raw_type.strip()
                else f"Use one of: {', '.join(SUPPORTED_SLIDE_TYPES)}.",
            )
        )
    else:
        slide_type = raw_type.strip()

    # title
    raw_title = raw_slide.get("title")
    if raw_title is None or (isinstance(raw_title, str) and not raw_title.strip()):
        issues.append(
            ValidationIssue(
                code="missing-field",
                severity="error",
                slide_id=slide_id,
                path=json_pointer("slides", index, "title"),
                message=f"slides[{index}].title is required.",
                suggestion="Provide a concise non-empty slide title.",
            )
        )
    elif not isinstance(raw_title, str):
        issues.append(
            ValidationIssue(
                code="invalid-type",
                severity="error",
                slide_id=slide_id,
                path=json_pointer("slides", index, "title"),
                message=f"slides[{index}].title must be a string, got {type(raw_title).__name__}.",
                suggestion="Provide title as a string.",
            )
        )
    else:
        if len(raw_title) > MAX_TITLE_CHARS:
            issues.append(
                ValidationIssue(
                    code="limit-exceeded",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "title"),
                    message=f"Slide title length ({len(raw_title)}) exceeds maximum of {MAX_TITLE_CHARS} characters.",
                    suggestion=f"Shorten the title to at most {MAX_TITLE_CHARS} characters.",
                )
            )
        elif len(raw_title) > WARN_TITLE_CHARS:
            issues.append(
                ValidationIssue(
                    code="long-title",
                    severity="warning",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "title"),
                    message=f"Title is {len(raw_title)} characters and may wrap (recommended max {WARN_TITLE_CHARS}).",
                    suggestion=f"Shorten the title to {WARN_TITLE_CHARS} characters or fewer.",
                )
            )

    # Optional string fields
    str_limits = {
        "subtitle": MAX_SUBTITLE_CHARS,
        "problem": MAX_TEXT_FIELD_CHARS,
        "answer": MAX_TEXT_FIELD_CHARS,
        "prompt": MAX_TEXT_FIELD_CHARS,
        "notes": MAX_NOTES_CHARS,
    }
    str_values: dict[str, str] = {}
    for field_name, max_len in str_limits.items():
        val = raw_slide.get(field_name)
        if val is None:
            str_values[field_name] = ""
            continue
        if not isinstance(val, str):
            issues.append(
                ValidationIssue(
                    code="invalid-type",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, field_name),
                    message=f"slides[{index}].{field_name} must be a string, got {type(val).__name__}.",
                    suggestion=f"Provide {field_name} as a string.",
                )
            )
            str_values[field_name] = ""
            continue
        if len(val) > max_len:
            issues.append(
                ValidationIssue(
                    code="limit-exceeded",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, field_name),
                    message=f"slides[{index}].{field_name} length ({len(val)}) exceeds maximum of {max_len} characters.",
                    suggestion=f"Shorten {field_name} to at most {max_len} characters.",
                )
            )
        str_values[field_name] = val

    # List fields
    lists: dict[str, list[Any] | None] = {}
    for list_name in ("content", "bullets", "columns", "equations", "steps", "sources"):
        raw_val = raw_slide.get(list_name)
        if raw_val is None:
            lists[list_name] = []
        elif not isinstance(raw_val, list):
            issues.append(
                ValidationIssue(
                    code="invalid-type",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, list_name),
                    message=f"slides[{index}].{list_name} must be a list, got {type(raw_val).__name__}.",
                    suggestion=f"Provide {list_name} as a JSON array.",
                )
            )
            lists[list_name] = None
        else:
            lists[list_name] = raw_val

    # Validate content items
    paragraphs: list[str] = []
    if lists["content"] is not None:
        for item_idx, item in enumerate(lists["content"]):
            if not isinstance(item, dict):
                issues.append(
                    ValidationIssue(
                        code="invalid-type",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "content", item_idx),
                        message=f"content[{item_idx}] must be an object with 'type' and 'text'.",
                        suggestion='Use {"type": "paragraph", "text": "..."}.',
                    )
                )
                continue
            item_type = item.get("type")
            item_text = item.get("text")
            if not isinstance(item_type, str) or not item_type.strip():
                issues.append(
                    ValidationIssue(
                        code="missing-field",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "content", item_idx, "type"),
                        message=f"content[{item_idx}].type must be a non-empty string.",
                        suggestion='Set type to "paragraph".',
                    )
                )
            if not isinstance(item_text, str) or not item_text.strip():
                issues.append(
                    ValidationIssue(
                        code="missing-field",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "content", item_idx, "text"),
                        message=f"content[{item_idx}].text must be a non-empty string.",
                        suggestion="Provide non-empty text for this content item.",
                    )
                )
            else:
                if len(item_text) > MAX_TEXT_FIELD_CHARS:
                    issues.append(
                        ValidationIssue(
                            code="limit-exceeded",
                            severity="error",
                            slide_id=slide_id,
                            path=json_pointer("slides", index, "content", item_idx, "text"),
                            message=f"content[{item_idx}].text exceeds {MAX_TEXT_FIELD_CHARS} characters.",
                            suggestion=f"Shorten the text to at most {MAX_TEXT_FIELD_CHARS} characters.",
                        )
                    )
                paragraphs.append(item_text)

    # Validate bullets, steps, sources string lists
    for list_name, max_item_len in (
        ("bullets", MAX_BULLET_CHARS),
        ("steps", MAX_BULLET_CHARS),
        ("sources", MAX_SOURCE_TITLE_CHARS),
    ):
        entries = lists[list_name]
        if entries is None:
            continue
        for item_idx, item in enumerate(entries):
            if not isinstance(item, str):
                issues.append(
                    ValidationIssue(
                        code="invalid-type",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, list_name, item_idx),
                        message=f"{list_name}[{item_idx}] must be a string, got {type(item).__name__}.",
                        suggestion=f"Provide each entry in {list_name} as a non-empty string.",
                    )
                )
            elif not item.strip():
                issues.append(
                    ValidationIssue(
                        code="invalid-value",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, list_name, item_idx),
                        message=f"{list_name}[{item_idx}] must be a non-empty string.",
                        suggestion=f"Remove blank entries or add text to {list_name}[{item_idx}].",
                    )
                )
            elif len(item) > max_item_len:
                issues.append(
                    ValidationIssue(
                        code="limit-exceeded",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, list_name, item_idx),
                        message=f"{list_name}[{item_idx}] exceeds {max_item_len} characters.",
                        suggestion=f"Shorten this item to at most {max_item_len} characters.",
                    )
                )

    # Check duplicate and missing sources on slide
    if lists["sources"]:
        seen_slide_sources: set[str] = set()
        for src_idx, src_id in enumerate(lists["sources"]):
            if not isinstance(src_id, str) or not src_id.strip():
                continue
            if src_id in seen_slide_sources:
                issues.append(
                    ValidationIssue(
                        code="invalid-value",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "sources", src_idx),
                        message=f"Duplicate source reference '{src_id}' on slide.",
                        suggestion="List each source ID at most once per slide.",
                    )
                )
            seen_slide_sources.add(src_id)
            if known_sources is not None and src_id not in known_sources:
                issues.append(
                    ValidationIssue(
                        code="missing-source",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "sources", src_idx),
                        message=f"Slide references undefined source '{src_id}'.",
                        suggestion=f"Add '{src_id}' to the top-level 'sources' object or remove the reference.",
                    )
                )

    # Validate columns
    if lists["columns"] is not None:
        if len(lists["columns"]) > 2:
            issues.append(
                ValidationIssue(
                    code="capacity-exceeded",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "columns"),
                    message=f"A slide supports at most 2 columns. This slide has {len(lists['columns'])}.",
                    suggestion="Keep at most 2 columns or split into multiple slides.",
                )
            )
        for col_idx, col in enumerate(lists["columns"]):
            if not isinstance(col, dict):
                issues.append(
                    ValidationIssue(
                        code="invalid-type",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "columns", col_idx),
                        message=f"columns[{col_idx}] must be an object.",
                        suggestion="Provide each column with 'heading' and 'bullets' or 'text'.",
                    )
                )
                continue
            _check_unknown_fields(col, COLUMN_FIELDS, ("slides", index, "columns", col_idx), issues, slide_id=slide_id)
            heading = col.get("heading")
            if not isinstance(heading, str) or not heading.strip():
                issues.append(
                    ValidationIssue(
                        code="missing-field",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "columns", col_idx, "heading"),
                        message=f"columns[{col_idx}].heading is required.",
                        suggestion="Add a non-empty heading string.",
                    )
                )
            col_text = col.get("text")
            col_bullets = col.get("bullets")
            has_text = isinstance(col_text, str) and bool(col_text.strip())
            has_bullets = False
            if col_text is not None and not has_text:
                issues.append(
                    ValidationIssue(
                        code="invalid-type" if not isinstance(col_text, str) else "invalid-value",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "columns", col_idx, "text"),
                        message=f"columns[{col_idx}].text must be a non-empty string.",
                        suggestion="Provide non-empty text or omit the text field.",
                    )
                )
            if col_bullets is not None:
                if not isinstance(col_bullets, list) or not col_bullets:
                    issues.append(
                        ValidationIssue(
                            code="invalid-type" if not isinstance(col_bullets, list) else "invalid-value",
                            severity="error",
                            slide_id=slide_id,
                            path=json_pointer("slides", index, "columns", col_idx, "bullets"),
                            message=f"columns[{col_idx}].bullets must be a non-empty list of strings.",
                            suggestion="Provide at least one non-empty bullet string.",
                        )
                    )
                else:
                    bad = False
                    for b_idx, b in enumerate(col_bullets):
                        if not isinstance(b, str) or not b.strip():
                            bad = True
                            issues.append(
                                ValidationIssue(
                                    code="invalid-type" if not isinstance(b, str) else "invalid-value",
                                    severity="error",
                                    slide_id=slide_id,
                                    path=json_pointer("slides", index, "columns", col_idx, "bullets", b_idx),
                                    message=f"columns[{col_idx}].bullets[{b_idx}] must be a non-empty string.",
                                    suggestion="Provide non-empty strings for column bullets.",
                                )
                            )
                    has_bullets = not bad and len(col_bullets) > 0
            if not has_text and not has_bullets and col_bullets is None:
                issues.append(
                    ValidationIssue(
                        code="missing-field",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "columns", col_idx),
                        message=f"columns[{col_idx}] requires 'text' or 'bullets'.",
                        suggestion="Add a non-empty 'text' string or 'bullets' list to the column.",
                    )
                )

    # Validate equations
    if lists["equations"] is not None:
        for eq_idx, eq in enumerate(lists["equations"]):
            if not isinstance(eq, dict):
                issues.append(
                    ValidationIssue(
                        code="invalid-type",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "equations", eq_idx),
                        message=f"equations[{eq_idx}] must be an object with a 'latex' string.",
                        suggestion='Use {"latex": "..."}.',
                    )
                )
                continue
            latex = eq.get("latex")
            if not isinstance(latex, str) or not latex.strip():
                issues.append(
                    ValidationIssue(
                        code="missing-field",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "equations", eq_idx, "latex"),
                        message=f"equations[{eq_idx}].latex is required.",
                        suggestion="Provide a non-empty LaTeX expression.",
                    )
                )
            elif len(latex) > MAX_EQUATION_LATEX_CHARS:
                issues.append(
                    ValidationIssue(
                        code="limit-exceeded",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "equations", eq_idx, "latex"),
                        message=f"equations[{eq_idx}].latex exceeds {MAX_EQUATION_LATEX_CHARS} characters.",
                        suggestion=f"Shorten the LaTeX expression to at most {MAX_EQUATION_LATEX_CHARS} characters.",
                    )
                )

    # Validate chart
    raw_chart = raw_slide.get("chart")
    if raw_chart is not None:
        if not isinstance(raw_chart, dict):
            issues.append(
                ValidationIssue(
                    code="invalid-type",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "chart"),
                    message=f"slides[{index}].chart must be an object, got {type(raw_chart).__name__}.",
                    suggestion="Provide chart as an object with 'type', 'categories', and 'series'.",
                )
            )
        else:
            _check_unknown_fields(raw_chart, CHART_FIELDS, ("slides", index, "chart"), issues, slide_id=slide_id)
            chart_type = raw_chart.get("type", "column")
            if not isinstance(chart_type, str) or chart_type not in SUPPORTED_CHART_TYPES:
                issues.append(
                    ValidationIssue(
                        code="invalid-value",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "chart", "type"),
                        message=f"chart.type '{chart_type}' is unsupported.",
                        suggestion=f"Use one of: {', '.join(SUPPORTED_CHART_TYPES)}.",
                    )
                )
            for opt_str in ("x_axis_title", "y_axis_title", "number_format"):
                if opt_str in raw_chart and raw_chart[opt_str] is not None and not isinstance(raw_chart[opt_str], str):
                    issues.append(
                        ValidationIssue(
                            code="invalid-type",
                            severity="error",
                            slide_id=slide_id,
                            path=json_pointer("slides", index, "chart", opt_str),
                            message=f"chart.{opt_str} must be a string.",
                            suggestion=f"Provide chart.{opt_str} as a string.",
                        )
                    )
            if "data_labels" in raw_chart and not isinstance(raw_chart["data_labels"], bool):
                issues.append(
                    ValidationIssue(
                        code="invalid-type",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "chart", "data_labels"),
                        message="chart.data_labels must be a boolean.",
                        suggestion="Use true or false for chart.data_labels.",
                    )
                )
            categories = raw_chart.get("categories")
            series = raw_chart.get("series")
            valid_cat_len: int | None = None
            if not isinstance(categories, list) or not categories:
                issues.append(
                    ValidationIssue(
                        code="missing-field" if categories is None or categories == [] else "invalid-type",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "chart", "categories"),
                        message="chart.categories must be a non-empty list.",
                        suggestion="Provide at least one category label.",
                    )
                )
            else:
                valid_cat_len = len(categories)
                for cat_idx, cat in enumerate(categories):
                    if isinstance(cat, bool) or not isinstance(cat, (str, int, float)):
                        issues.append(
                            ValidationIssue(
                                code="invalid-type",
                                severity="error",
                                slide_id=slide_id,
                                path=json_pointer("slides", index, "chart", "categories", cat_idx),
                                message=f"chart.categories[{cat_idx}] must be a string or number.",
                                suggestion="Use string or finite numeric category labels.",
                            )
                        )
                    elif isinstance(cat, float) and not math.isfinite(cat):
                        issues.append(
                            ValidationIssue(
                                code="non-finite-number",
                                severity="error",
                                slide_id=slide_id,
                                path=json_pointer("slides", index, "chart", "categories", cat_idx),
                                message=f"chart.categories[{cat_idx}] must be a finite number.",
                                suggestion="Replace NaN or Infinity with a finite value.",
                            )
                        )

            if not isinstance(series, list) or not series:
                issues.append(
                    ValidationIssue(
                        code="missing-field" if series is None or series == [] else "invalid-type",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "chart", "series"),
                        message="chart.series must be a non-empty list.",
                        suggestion="Provide at least one data series with 'name' and 'values'.",
                    )
                )
            else:
                for s_idx, s_item in enumerate(series):
                    if not isinstance(s_item, dict):
                        issues.append(
                            ValidationIssue(
                                code="invalid-type",
                                severity="error",
                                slide_id=slide_id,
                                path=json_pointer("slides", index, "chart", "series", s_idx),
                                message=f"chart.series[{s_idx}] must be an object.",
                                suggestion="Provide each series with 'name' and 'values'.",
                            )
                        )
                        continue
                    _check_unknown_fields(
                        s_item,
                        CHART_SERIES_FIELDS,
                        ("slides", index, "chart", "series", s_idx),
                        issues,
                        slide_id=slide_id,
                    )
                    s_name = s_item.get("name")
                    if not isinstance(s_name, str) or not s_name.strip():
                        issues.append(
                            ValidationIssue(
                                code="missing-field",
                                severity="error",
                                slide_id=slide_id,
                                path=json_pointer("slides", index, "chart", "series", s_idx, "name"),
                                message=f"chart.series[{s_idx}].name is required.",
                                suggestion="Provide a non-empty series name.",
                            )
                        )
                    vals = s_item.get("values")
                    if not isinstance(vals, list) or not vals:
                        issues.append(
                            ValidationIssue(
                                code="missing-field" if vals is None or vals == [] else "invalid-type",
                                severity="error",
                                slide_id=slide_id,
                                path=json_pointer("slides", index, "chart", "series", s_idx, "values"),
                                message=f"chart.series[{s_idx}].values must be a non-empty list of finite numbers.",
                                suggestion="Provide numeric values matching the length of chart.categories.",
                            )
                        )
                        continue
                    if valid_cat_len is not None and len(vals) != valid_cat_len:
                        issues.append(
                            ValidationIssue(
                                code="invalid-value",
                                severity="error",
                                slide_id=slide_id,
                                path=json_pointer("slides", index, "chart", "series", s_idx, "values"),
                                message=f"chart.series[{s_idx}].values has {len(vals)} entries, but chart.categories has {valid_cat_len}.",
                                suggestion="Match the number of values to the number of categories.",
                            )
                        )
                    for v_idx, v in enumerate(vals):
                        if not _is_number(v):
                            issues.append(
                                ValidationIssue(
                                    code="invalid-type",
                                    severity="error",
                                    slide_id=slide_id,
                                    path=json_pointer("slides", index, "chart", "series", s_idx, "values", v_idx),
                                    message=f"chart.series[{s_idx}].values[{v_idx}] must be numeric, got {type(v).__name__}.",
                                    suggestion="Use finite integers or floats.",
                                )
                            )
                        elif not math.isfinite(v):
                            issues.append(
                                ValidationIssue(
                                    code="non-finite-number",
                                    severity="error",
                                    slide_id=slide_id,
                                    path=json_pointer("slides", index, "chart", "series", s_idx, "values", v_idx),
                                    message=f"chart.series[{s_idx}].values[{v_idx}] is non-finite ({v}).",
                                    suggestion="Replace NaN or Infinity with a finite number.",
                                )
                            )

    # Content model v2: image (with SSRF remote URL blocking)
    raw_image = raw_slide.get("image")
    if raw_image is not None:
        if not isinstance(raw_image, dict):
            issues.append(
                ValidationIssue(
                    code="invalid-image",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "image"),
                    message=f"slides[{index}].image must be an object, got {type(raw_image).__name__}.",
                    suggestion="Provide image as an object with data_base64, mime_type, and alt_text.",
                )
            )
        else:
            _check_unknown_fields(raw_image, IMAGE_FIELDS, ("slides", index, "image"), issues, slide_id=slide_id)
            img_url = raw_image.get("url")
            b64 = raw_image.get("data_base64")
            if isinstance(img_url, str) and img_url.strip():
                issues.append(
                    ValidationIssue(
                        code="remote-url-disallowed",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "image", "url"),
                        message="Remote HTTP/HTTPS image URLs are disallowed to prevent SSRF.",
                        suggestion="Embed the image inline using data_base64 and mime_type.",
                    )
                )
            elif isinstance(b64, str) and REMOTE_URL_RE.match(b64):
                issues.append(
                    ValidationIssue(
                        code="remote-url-disallowed",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "image", "data_base64"),
                        message="Remote HTTP/HTTPS image URLs are disallowed to prevent SSRF.",
                        suggestion="Embed the image inline using base64-encoded PNG/JPEG bytes.",
                    )
                )
            else:
                alt = raw_image.get("alt_text")
                if not isinstance(alt, str) or not alt.strip():
                    issues.append(
                        ValidationIssue(
                            code="invalid-image",
                            severity="error",
                            slide_id=slide_id,
                            path=json_pointer("slides", index, "image", "alt_text"),
                            message="image.alt_text is required and must be a non-empty string.",
                            suggestion="Provide descriptive alt_text for screen readers.",
                        )
                    )
                mime = raw_image.get("mime_type")
                if not isinstance(mime, str) or mime.lower() not in SUPPORTED_IMAGE_MIME_TYPES:
                    issues.append(
                        ValidationIssue(
                            code="invalid-image",
                            severity="error",
                            slide_id=slide_id,
                            path=json_pointer("slides", index, "image", "mime_type"),
                            message=f"image.mime_type '{mime}' is unsupported.",
                            suggestion=f"Use one of: {', '.join(SUPPORTED_IMAGE_MIME_TYPES)}.",
                        )
                    )
                if not isinstance(b64, str) or not b64.strip():
                    issues.append(
                        ValidationIssue(
                            code="invalid-image",
                            severity="error",
                            slide_id=slide_id,
                            path=json_pointer("slides", index, "image", "data_base64"),
                            message="image.data_base64 is required.",
                            suggestion="Provide base64-encoded PNG or JPEG image bytes.",
                        )
                    )
                else:
                    try:
                        decoded = base64.b64decode(b64.strip(), validate=True)
                    except (binascii.Error, ValueError):
                        issues.append(
                            ValidationIssue(
                                code="invalid-image",
                                severity="error",
                                slide_id=slide_id,
                                path=json_pointer("slides", index, "image", "data_base64"),
                                message="image.data_base64 is not valid base64 data.",
                                suggestion="Encode image bytes using standard base64.",
                            )
                        )
                    else:
                        if not decoded:
                            issues.append(
                                ValidationIssue(
                                    code="invalid-image",
                                    severity="error",
                                    slide_id=slide_id,
                                    path=json_pointer("slides", index, "image", "data_base64"),
                                    message="Decoded image data is empty.",
                                    suggestion="Provide non-empty base64-encoded image bytes.",
                                )
                            )
                        elif len(decoded) > MAX_IMAGE_BYTES:
                            issues.append(
                                ValidationIssue(
                                    code="limit-exceeded",
                                    severity="error",
                                    slide_id=slide_id,
                                    path=json_pointer("slides", index, "image", "data_base64"),
                                    message=f"Decoded image size ({len(decoded)} bytes) exceeds maximum of {MAX_IMAGE_BYTES} bytes.",
                                    suggestion="Compress or resize the image below 2 MiB.",
                                )
                            )

    # Content model v2: table
    raw_table = raw_slide.get("table")
    if raw_table is not None:
        if not isinstance(raw_table, dict):
            issues.append(
                ValidationIssue(
                    code="invalid-type",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "table"),
                    message=f"slides[{index}].table must be an object.",
                    suggestion="Provide table as an object with 'headers' and 'rows'.",
                )
            )
        else:
            _check_unknown_fields(raw_table, TABLE_FIELDS, ("slides", index, "table"), issues, slide_id=slide_id)
            headers = raw_table.get("headers")
            rows = raw_table.get("rows")
            header_len: int | None = None
            if not isinstance(headers, list) or not headers:
                issues.append(
                    ValidationIssue(
                        code="missing-field" if headers is None or headers == [] else "invalid-type",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "table", "headers"),
                        message="table.headers must be a non-empty list of strings.",
                        suggestion="Provide column header strings.",
                    )
                )
            else:
                header_len = len(headers)
                if header_len > MAX_TABLE_COLS:
                    issues.append(
                        ValidationIssue(
                            code="capacity-exceeded",
                            severity="error",
                            slide_id=slide_id,
                            path=json_pointer("slides", index, "table", "headers"),
                            message=f"A table supports at most {MAX_TABLE_COLS} columns (got {header_len}).",
                            suggestion=f"Reduce table columns to at most {MAX_TABLE_COLS}.",
                        )
                    )
                for h_idx, h in enumerate(headers):
                    if not isinstance(h, str) or not h.strip():
                        issues.append(
                            ValidationIssue(
                                code="invalid-value",
                                severity="error",
                                slide_id=slide_id,
                                path=json_pointer("slides", index, "table", "headers", h_idx),
                                message=f"table.headers[{h_idx}] must be a non-empty string.",
                                suggestion="Provide non-empty header text.",
                            )
                        )
            if not isinstance(rows, list) or not rows:
                issues.append(
                    ValidationIssue(
                        code="missing-field" if rows is None or rows == [] else "invalid-type",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "table", "rows"),
                        message="table.rows must be a non-empty list of rows.",
                        suggestion="Provide at least one row of cells.",
                    )
                )
            else:
                if len(rows) > MAX_TABLE_ROWS:
                    issues.append(
                        ValidationIssue(
                            code="capacity-exceeded",
                            severity="error",
                            slide_id=slide_id,
                            path=json_pointer("slides", index, "table", "rows"),
                            message=f"A table supports at most {MAX_TABLE_ROWS} rows (got {len(rows)}).",
                            suggestion=f"Reduce table rows to at most {MAX_TABLE_ROWS} or split across slides.",
                        )
                    )
                for r_idx, row in enumerate(rows):
                    if not isinstance(row, list):
                        issues.append(
                            ValidationIssue(
                                code="invalid-type",
                                severity="error",
                                slide_id=slide_id,
                                path=json_pointer("slides", index, "table", "rows", r_idx),
                                message=f"table.rows[{r_idx}] must be a list of cells.",
                                suggestion="Provide each row as an array of strings or numbers.",
                            )
                        )
                    elif header_len is not None and len(row) != header_len:
                        issues.append(
                            ValidationIssue(
                                code="invalid-value",
                                severity="error",
                                slide_id=slide_id,
                                path=json_pointer("slides", index, "table", "rows", r_idx),
                                message=f"table.rows[{r_idx}] has {len(row)} cells, expected {header_len}.",
                                suggestion="Match cell count to table.headers length.",
                            )
                        )

    # Content model v2: code
    raw_code = raw_slide.get("code")
    if raw_code is not None:
        if not isinstance(raw_code, dict):
            issues.append(
                ValidationIssue(
                    code="invalid-type",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "code"),
                    message=f"slides[{index}].code must be an object.",
                    suggestion="Provide code as an object with 'source' and optional 'language'.",
                )
            )
        else:
            _check_unknown_fields(raw_code, CODE_FIELDS, ("slides", index, "code"), issues, slide_id=slide_id)
            src = raw_code.get("source")
            if not isinstance(src, str) or not src.strip():
                issues.append(
                    ValidationIssue(
                        code="missing-field",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "code", "source"),
                        message="code.source must be a non-empty string.",
                        suggestion="Provide the code snippet in code.source.",
                    )
                )
            elif len(src) > MAX_CODE_CHARS:
                issues.append(
                    ValidationIssue(
                        code="limit-exceeded",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "code", "source"),
                        message=f"code.source exceeds {MAX_CODE_CHARS} characters.",
                        suggestion=f"Shorten code.source to at most {MAX_CODE_CHARS} characters.",
                    )
                )

    # Content model v2: callout
    raw_callout = raw_slide.get("callout")
    if raw_callout is not None:
        if not isinstance(raw_callout, dict):
            issues.append(
                ValidationIssue(
                    code="invalid-type",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "callout"),
                    message=f"slides[{index}].callout must be an object.",
                    suggestion="Provide callout as an object with 'text' and optional 'heading'/'tone'.",
                )
            )
        else:
            _check_unknown_fields(raw_callout, CALLOUT_FIELDS, ("slides", index, "callout"), issues, slide_id=slide_id)
            ctext = raw_callout.get("text")
            if not isinstance(ctext, str) or not ctext.strip():
                issues.append(
                    ValidationIssue(
                        code="missing-field",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "callout", "text"),
                        message="callout.text must be a non-empty string.",
                        suggestion="Provide non-empty callout text.",
                    )
                )
            tone = raw_callout.get("tone")
            if tone is not None and (not isinstance(tone, str) or tone not in CALLOUT_TONES):
                issues.append(
                    ValidationIssue(
                        code="invalid-value",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "callout", "tone"),
                        message=f"callout.tone '{tone}' is unsupported.",
                        suggestion=f"Use one of: {', '.join(sorted(CALLOUT_TONES))}.",
                    )
                )

    # Slide-type specific requirements and capacities
    bullets = lists["bullets"] or []
    steps = lists["steps"] or []
    columns = lists["columns"] or []
    equations = lists["equations"] or []
    sources_list = lists["sources"] or []

    if slide_type == "concept":
        if not (str_values["subtitle"].strip() or paragraphs or bullets):
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index),
                    message="A concept slide requires subtitle, content, or bullets.",
                    suggestion="Add a subtitle, at least one content paragraph, or bullets.",
                )
            )
        side_items = paragraphs[1:] if len(paragraphs) > 1 else bullets
        max_side = SLIDE_CAPACITIES["concept"]["max_side_items"]
        if len(side_items) > max_side:
            field_path = "content" if len(paragraphs) > 1 else "bullets"
            excess = len(side_items) - max_side
            issues.append(
                ValidationIssue(
                    code="capacity-exceeded",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, field_path),
                    message=f"A concept slide shows at most {max_side} side items. This slide has {len(side_items)}.",
                    suggestion=f"Remove {excess} item{'s' if excess != 1 else ''} or split the slide.",
                )
            )

    elif slide_type == "bullets":
        if lists["bullets"] is not None and not bullets:
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "bullets"),
                    message="A bullets slide requires at least one bullet.",
                    suggestion="Add a non-empty 'bullets' list.",
                )
            )

    elif slide_type in {"two_column", "comparison"}:
        if lists["columns"] is not None and len(columns) < 2:
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "columns"),
                    message=f"A {slide_type} slide requires exactly 2 columns (got {len(columns)}).",
                    suggestion="Provide 2 column objects in 'columns'.",
                )
            )

    elif slide_type == "equation_explanation":
        if lists["equations"] is not None:
            if not equations:
                issues.append(
                    ValidationIssue(
                        code="missing-field",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "equations"),
                        message="An equation_explanation slide requires 1 equation.",
                        suggestion='Add an equation entry such as {"latex": "y = mx + b"}.',
                    )
                )
            else:
                max_eq = SLIDE_CAPACITIES["equation_explanation"]["max_equations"]
                if len(equations) > max_eq:
                    excess = len(equations) - max_eq
                    issues.append(
                        ValidationIssue(
                            code="capacity-exceeded",
                            severity="error",
                            slide_id=slide_id,
                            path=json_pointer("slides", index, "equations"),
                            message=f"An equation_explanation slide shows at most {max_eq} equation. This slide has {len(equations)}.",
                            suggestion=f"Remove {excess} equation{'s' if excess != 1 else ''} or split across multiple slides.",
                        )
                    )

    elif slide_type == "chart":
        if raw_chart is None:
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "chart"),
                    message="A chart slide requires chart data.",
                    suggestion="Add a 'chart' object with type, categories, and series.",
                )
            )
        if not sources_list and not any(word in str_values["notes"].lower() for word in ("illustrative", "synthetic")):
            issues.append(
                ValidationIssue(
                    code="missing-chart-source",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "sources"),
                    message="A chart slide requires a source reference or an illustrative/synthetic note.",
                    suggestion="Add a source ID to 'sources' or mention 'illustrative' or 'synthetic' in 'notes'.",
                )
            )

    elif slide_type == "process":
        if lists["steps"] is not None:
            min_steps = SLIDE_CAPACITIES["process"]["min_steps"]
            max_steps = SLIDE_CAPACITIES["process"]["max_steps"]
            if len(steps) < min_steps:
                issues.append(
                    ValidationIssue(
                        code="missing-field",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "steps"),
                        message=f"A process slide requires at least {min_steps} steps (got {len(steps)}).",
                        suggestion=f"Provide between {min_steps} and {max_steps} process steps.",
                    )
                )
            elif len(steps) > max_steps:
                excess = len(steps) - max_steps
                issues.append(
                    ValidationIssue(
                        code="capacity-exceeded",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, "steps"),
                        message=f"A process slide shows at most {max_steps} steps. This slide has {len(steps)}.",
                        suggestion=f"Remove {excess} step{'s' if excess != 1 else ''} or split the process across two slides.",
                    )
                )

    elif slide_type == "worked_example":
        if not str_values["problem"].strip():
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "problem"),
                    message="A worked_example slide requires a non-empty 'problem'.",
                    suggestion="Add a 'problem' statement.",
                )
            )
        if lists["steps"] is not None and not steps:
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "steps"),
                    message="A worked_example slide requires at least one step in 'steps'.",
                    suggestion="Add solution steps in 'steps'.",
                )
            )
        if not str_values["answer"].strip():
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "answer"),
                    message="A worked_example slide requires a non-empty 'answer'.",
                    suggestion="Add the final 'answer' string.",
                )
            )

    elif slide_type == "exercise":
        if not str_values["prompt"].strip():
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "prompt"),
                    message="An exercise slide requires a non-empty 'prompt'.",
                    suggestion="Add an exercise 'prompt' for students.",
                )
            )

    elif slide_type == "summary":
        if not (bullets or paragraphs):
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "bullets"),
                    message="A summary slide requires 'bullets' or 'content'.",
                    suggestion="Add up to 4 takeaway items in 'bullets'.",
                )
            )
        else:
            drawn = bullets if bullets else paragraphs
            max_items = SLIDE_CAPACITIES["summary"]["max_items"]
            if len(drawn) > max_items:
                field_path = "bullets" if bullets else "content"
                excess = len(drawn) - max_items
                issues.append(
                    ValidationIssue(
                        code="capacity-exceeded",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index, field_path),
                        message=f"A summary slide shows at most {max_items} items. This slide has {len(drawn)}.",
                        suggestion=f"Remove {excess} item{'s' if excess != 1 else ''} or split the slide.",
                    )
                )

    elif slide_type == "image":
        if raw_image is None:
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "image"),
                    message="An image slide requires an 'image' object.",
                    suggestion="Add an 'image' object with data_base64, mime_type, and alt_text.",
                )
            )

    elif slide_type == "table":
        if raw_table is None:
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "table"),
                    message="A table slide requires a 'table' object.",
                    suggestion="Add a 'table' object with 'headers' and 'rows'.",
                )
            )

    elif slide_type == "code":
        if raw_code is None:
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "code"),
                    message="A code slide requires a 'code' object.",
                    suggestion="Add a 'code' object with 'source' and optional 'language'.",
                )
            )

    elif slide_type == "callout":
        if raw_callout is None and not (str_values["subtitle"].strip() or paragraphs or bullets):
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "callout"),
                    message="A callout slide requires 'callout', 'subtitle', 'content', or 'bullets'.",
                    suggestion="Add a 'callout' object with 'text' (and optional 'heading'/'tone').",
                )
            )

    elif slide_type == "agenda":
        agenda_items = bullets or steps
        if not agenda_items:
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, "bullets"),
                    message="An agenda slide requires items in 'bullets' or 'steps'.",
                    suggestion="Add up to 8 agenda items in 'bullets'.",
                )
            )
        elif len(agenda_items) > MAX_AGENDA_ITEMS:
            field_path = "bullets" if bullets else "steps"
            excess = len(agenda_items) - MAX_AGENDA_ITEMS
            issues.append(
                ValidationIssue(
                    code="capacity-exceeded",
                    severity="error",
                    slide_id=slide_id,
                    path=json_pointer("slides", index, field_path),
                    message=f"An agenda slide shows at most {MAX_AGENDA_ITEMS} items. This slide has {len(agenda_items)}.",
                    suggestion=f"Remove {excess} item{'s' if excess != 1 else ''} or group agenda topics.",
                )
            )

    # Dense bullets warning (for slides that do not already have a lower hard capacity error)
    if len(bullets) > WARN_BULLETS_COUNT and slide_type not in {"summary", "concept"}:
        issues.append(
            ValidationIssue(
                code="dense-bullets",
                severity="warning",
                slide_id=slide_id,
                path=json_pointer("slides", index, "bullets"),
                message=f"Slide has {len(bullets)} bullets (recommended max {WARN_BULLETS_COUNT}).",
                suggestion=f"Reduce to {WARN_BULLETS_COUNT} or fewer bullets or split the slide.",
            )
        )


def validate_ir_issues(deck: Any) -> tuple[PresentationSpec | None, list[ValidationIssue]]:
    """Validate raw IR input and collect all errors and warnings in one pass.

    Never raises; unexpected exceptions are captured as ``validation-internal-error``.
    """
    issues: list[ValidationIssue] = []
    try:
        if not isinstance(deck, dict):
            issues.append(
                ValidationIssue(
                    code="invalid-type",
                    severity="error",
                    path="",
                    message=f"The presentation IR must be a JSON object, got {type(deck).__name__}.",
                    suggestion="Pass a JSON object matching lectureforge://schema/presentation.",
                )
            )
            return None, issues

        # IR byte size limit
        try:
            encoded_size = len(json.dumps(deck, allow_nan=True).encode("utf-8"))
        except (TypeError, ValueError):
            encoded_size = 0
        if encoded_size > MAX_IR_BYTES:
            issues.append(
                ValidationIssue(
                    code="limit-exceeded",
                    severity="error",
                    path="",
                    message=f"Presentation IR size ({encoded_size} bytes) exceeds maximum of {MAX_IR_BYTES} bytes.",
                    suggestion="Reduce text or slide count to stay within the IR size limit.",
                )
            )
            return None, issues

        # Unknown root fields
        _check_unknown_fields(deck, ROOT_FIELDS, (), issues)

        # schema_version
        if "schema_version" in deck:
            sv = deck["schema_version"]
            if not _is_int(sv):
                issues.append(
                    ValidationIssue(
                        code="invalid-type",
                        severity="error",
                        path="/schema_version",
                        message=f"schema_version must be an integer, got {type(sv).__name__}.",
                        suggestion=f"Set schema_version to {SCHEMA_VERSION} or omit it.",
                    )
                )
            elif sv != SCHEMA_VERSION:
                issues.append(
                    ValidationIssue(
                        code="unsupported-schema-version",
                        severity="error",
                        path="/schema_version",
                        message=f"schema_version {sv} is not supported (expected {SCHEMA_VERSION}).",
                        suggestion=f"Set schema_version to {SCHEMA_VERSION}.",
                    )
                )

        # presentation metadata
        raw_meta = deck.get("presentation")
        declared_slide_count: int | None = None
        if raw_meta is None:
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    path="/presentation",
                    message="presentation metadata object is required.",
                    suggestion="Add a 'presentation' object with title, audience, and slide_count.",
                )
            )
        elif not isinstance(raw_meta, dict):
            issues.append(
                ValidationIssue(
                    code="invalid-type",
                    severity="error",
                    path="/presentation",
                    message=f"presentation must be an object, got {type(raw_meta).__name__}.",
                    suggestion="Provide presentation as a JSON object.",
                )
            )
        else:
            _check_unknown_fields(raw_meta, PRESENTATION_FIELDS, ("presentation",), issues)
            for req_key in ("title", "audience"):
                val = raw_meta.get(req_key)
                if val is None or (isinstance(val, str) and not val.strip()):
                    issues.append(
                        ValidationIssue(
                            code="missing-field",
                            severity="error",
                            path=json_pointer("presentation", req_key),
                            message=f"presentation.{req_key} is required.",
                            suggestion=f"Provide a non-empty string for presentation.{req_key}.",
                        )
                    )
                elif not isinstance(val, str):
                    issues.append(
                        ValidationIssue(
                            code="invalid-type",
                            severity="error",
                            path=json_pointer("presentation", req_key),
                            message=f"presentation.{req_key} must be a string, got {type(val).__name__}.",
                            suggestion=f"Provide presentation.{req_key} as a string.",
                        )
                    )
                elif len(val) > MAX_TITLE_CHARS:
                    issues.append(
                        ValidationIssue(
                            code="limit-exceeded",
                            severity="error",
                            path=json_pointer("presentation", req_key),
                            message=f"presentation.{req_key} exceeds {MAX_TITLE_CHARS} characters.",
                            suggestion=f"Shorten presentation.{req_key} to at most {MAX_TITLE_CHARS} characters.",
                        )
                    )

            if "language" in raw_meta:
                lang = raw_meta["language"]
                if not isinstance(lang, str) or not lang.strip():
                    issues.append(
                        ValidationIssue(
                            code="invalid-type" if not isinstance(lang, str) else "invalid-value",
                            severity="error",
                            path="/presentation/language",
                            message="presentation.language must be a non-empty string.",
                            suggestion="Use a language name such as 'English'.",
                        )
                    )

            if "author" in raw_meta and raw_meta["author"] is not None:
                author = raw_meta["author"]
                if not isinstance(author, str):
                    issues.append(
                        ValidationIssue(
                            code="invalid-type",
                            severity="error",
                            path="/presentation/author",
                            message=f"presentation.author must be a string, got {type(author).__name__}.",
                            suggestion="Provide presentation.author as a string.",
                        )
                    )
                elif len(author) > MAX_TITLE_CHARS:
                    issues.append(
                        ValidationIssue(
                            code="limit-exceeded",
                            severity="error",
                            path="/presentation/author",
                            message=f"presentation.author exceeds {MAX_TITLE_CHARS} characters.",
                            suggestion=f"Shorten presentation.author to at most {MAX_TITLE_CHARS} characters.",
                        )
                    )

            if "include_references_slide" in raw_meta:
                inc_refs = raw_meta["include_references_slide"]
                if not isinstance(inc_refs, bool):
                    issues.append(
                        ValidationIssue(
                            code="invalid-type",
                            severity="error",
                            path="/presentation/include_references_slide",
                            message=f"presentation.include_references_slide must be a boolean, got {type(inc_refs).__name__}.",
                            suggestion="Use true or false for presentation.include_references_slide.",
                        )
                    )

            if "slide_count" not in raw_meta or raw_meta["slide_count"] is None:
                issues.append(
                    ValidationIssue(
                        code="missing-field",
                        severity="error",
                        path="/presentation/slide_count",
                        message="presentation.slide_count is required.",
                        suggestion="Set presentation.slide_count to the integer number of slides.",
                    )
                )
            else:
                sc = raw_meta["slide_count"]
                if not _is_int(sc):
                    issues.append(
                        ValidationIssue(
                            code="invalid-type",
                            severity="error",
                            path="/presentation/slide_count",
                            message=f"presentation.slide_count must be an integer, got {type(sc).__name__} ({sc!r}).",
                            suggestion="Provide presentation.slide_count as an integer matching len(slides).",
                        )
                    )
                elif sc < MIN_SLIDES:
                    issues.append(
                        ValidationIssue(
                            code="invalid-value",
                            severity="error",
                            path="/presentation/slide_count",
                            message=f"presentation.slide_count must be at least {MIN_SLIDES} (got {sc}).",
                            suggestion=f"Set presentation.slide_count to a positive integer up to {MAX_SLIDES}.",
                        )
                    )
                elif sc > MAX_SLIDES:
                    issues.append(
                        ValidationIssue(
                            code="limit-exceeded",
                            severity="error",
                            path="/presentation/slide_count",
                            message=f"presentation.slide_count ({sc}) exceeds the maximum of {MAX_SLIDES} slides.",
                            suggestion=f"Reduce the presentation to at most {MAX_SLIDES} slides.",
                        )
                    )
                    declared_slide_count = sc
                else:
                    declared_slide_count = sc

        # theme
        _validate_theme(deck.get("theme"), issues)

        # sources
        raw_sources = deck.get("sources")
        known_sources: set[str] | None = None
        if raw_sources is None or isinstance(raw_sources, dict):
            known_sources = _validate_sources(raw_sources, issues)
        else:
            _validate_sources(raw_sources, issues)

        # slides
        raw_slides = deck.get("slides")
        if raw_slides is None:
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    path="/slides",
                    message="slides array is required.",
                    suggestion="Provide a non-empty list of slides.",
                )
            )
        elif not isinstance(raw_slides, list):
            issues.append(
                ValidationIssue(
                    code="invalid-type",
                    severity="error",
                    path="/slides",
                    message=f"slides must be a list, got {type(raw_slides).__name__}.",
                    suggestion="Provide slides as a JSON array.",
                )
            )
        elif len(raw_slides) < MIN_SLIDES:
            issues.append(
                ValidationIssue(
                    code="missing-field",
                    severity="error",
                    path="/slides",
                    message="slides must contain at least 1 slide.",
                    suggestion="Add at least a title slide and a summary or exercise slide.",
                )
            )
        elif len(raw_slides) > MAX_SLIDES:
            issues.append(
                ValidationIssue(
                    code="limit-exceeded",
                    severity="error",
                    path="/slides",
                    message=f"Deck contains {len(raw_slides)} slides, exceeding the maximum of {MAX_SLIDES} slides.",
                    suggestion=f"Reduce the deck to at most {MAX_SLIDES} slides.",
                )
            )
        else:
            if declared_slide_count is not None and declared_slide_count != len(raw_slides):
                issues.append(
                    ValidationIssue(
                        code="slide-count-mismatch",
                        severity="error",
                        path="/presentation/slide_count",
                        message=f"presentation.slide_count is {declared_slide_count}, but {len(raw_slides)} slides were supplied.",
                        suggestion=f"Set presentation.slide_count to {len(raw_slides)}.",
                    )
                )

            seen_ids: set[str] = set()
            for index, raw_slide in enumerate(raw_slides):
                try:
                    _validate_slide(raw_slide, index, seen_ids, known_sources, issues)
                except Exception as exc:  # pragma: no cover - defensive per-slide isolation
                    issues.append(
                        ValidationIssue(
                            code="validation-internal-error",
                            severity="error",
                            path=json_pointer("slides", index),
                            message=f"Unexpected error validating slide {index}: {exc}",
                            suggestion="Check the structure of this slide.",
                        )
                    )

            # Opening and closing slide order checks
            first = raw_slides[0]
            if isinstance(first, dict) and isinstance(first.get("type"), str) and first["type"].strip() in _SUPPORTED_SLIDE_SET:
                if first["type"].strip() != "title":
                    first_id = first.get("id") if isinstance(first.get("id"), str) else None
                    issues.append(
                        ValidationIssue(
                            code="invalid-slide-order",
                            severity="error",
                            slide_id=first_id,
                            path="/slides/0/type",
                            message=f"The first slide must be a 'title' slide (got '{first['type']}').",
                            suggestion="Start the presentation with a slide of type 'title'.",
                        )
                    )
            last = raw_slides[-1]
            if isinstance(last, dict) and isinstance(last.get("type"), str) and last["type"].strip() in _SUPPORTED_SLIDE_SET:
                if last["type"].strip() not in {"summary", "exercise"}:
                    last_id = last.get("id") if isinstance(last.get("id"), str) else None
                    issues.append(
                        ValidationIssue(
                            code="invalid-slide-order",
                            severity="error",
                            slide_id=last_id,
                            path=json_pointer("slides", len(raw_slides) - 1, "type"),
                            message=f"The final slide must be a 'summary' or 'exercise' slide (got '{last['type']}').",
                            suggestion="End the presentation with a 'summary' or 'exercise' slide.",
                        )
                    )

        has_errors = any(issue.severity == "error" for issue in issues)
        if has_errors:
            return None, issues

        spec = PresentationSpec.from_dict(deck)
        # Run ENH-02 deterministic text-fit and WCAG contrast checks
        from ..fit import validate_presentation_fit

        issues.extend(validate_presentation_fit(spec))

        # Also include equation-fallback warnings using the native OMML converter
        for slide_idx, slide in enumerate(spec.slides):
            for eq_idx, eq in enumerate(slide.equations):
                latex = str(eq.get("latex", "")).strip()
                unsupported = find_unsupported_omml_commands(latex)
                if unsupported:
                    cmds = ", ".join(unsupported)
                    issues.append(
                        ValidationIssue(
                            code="equation-fallback",
                            severity="warning",
                            slide_id=slide.id,
                            path=json_pointer("slides", slide_idx, "equations", eq_idx, "latex"),
                            message=f"Unsupported LaTeX command(s): {cmds}. Equation will render as plain LaTeX source in a styled box.",
                            suggestion="Replace unsupported commands with supported OMML LaTeX or accept the styled LaTeX source box.",
                        )
                    )
        if any(issue.severity == "error" for issue in issues):
            return None, issues
        return spec, issues
    except Exception as exc:
        issues.append(
            ValidationIssue(
                code="validation-internal-error",
                severity="error",
                path="",
                message=f"Validation encountered an unexpected error: {exc}",
                suggestion="Check the Presentation IR structure and retry.",
            )
        )
        return None, issues


def validate_presentation_ir(deck: Any, *, include_canonical: bool = False) -> dict[str, Any]:
    """Validate a raw Presentation IR dict and return the structured ENH-01 response.

    Never raises an unhandled exception.
    """
    spec, raw_issues = validate_ir_issues(deck)
    capped = sort_and_cap_issues(raw_issues, max_issues=MAX_ISSUES)
    issues_dicts = [item.to_dict() for item in capped]
    errors = [item for item in issues_dicts if item["severity"] == "error"]
    warnings = [item for item in issues_dicts if item["severity"] == "warning"]

    result: dict[str, Any] = {
        "valid": len(errors) == 0,
        "schema_version": SCHEMA_VERSION,
        "errors": errors,
        "warnings": warnings,
        "issues": issues_dicts,
        "limits_uri": LIMITS_URI,
    }
    if spec is not None:
        result.update(
            title=spec.title,
            audience=spec.audience,
            slide_count=len(spec.slides),
            slide_types=[slide.type for slide in spec.slides],
        )
        if include_canonical:
            result["canonical_ir"] = spec.to_dict()
    return result


def validate_content(spec: PresentationSpec) -> list[ValidationIssue]:
    """Run content-level warnings on an already-constructed PresentationSpec."""
    issues: list[ValidationIssue] = []
    for index, slide in enumerate(spec.slides):
        if len(slide.title) > WARN_TITLE_CHARS:
            issues.append(
                ValidationIssue(
                    code="long-title",
                    severity="warning",
                    slide_id=slide.id,
                    path=json_pointer("slides", index, "title"),
                    message=f"Title is {len(slide.title)} characters and may wrap (recommended max {WARN_TITLE_CHARS}).",
                    suggestion=f"Shorten the title to {WARN_TITLE_CHARS} characters or fewer.",
                )
            )
        if len(slide.bullets) > WARN_BULLETS_COUNT and slide.type not in {"summary", "concept"}:
            issues.append(
                ValidationIssue(
                    code="dense-bullets",
                    severity="warning",
                    slide_id=slide.id,
                    path=json_pointer("slides", index, "bullets"),
                    message=f"Slide has {len(slide.bullets)} bullets (recommended max {WARN_BULLETS_COUNT}).",
                    suggestion=f"Reduce to {WARN_BULLETS_COUNT} or fewer bullets or split the slide.",
                )
            )
    return issues


def validate_geometry(presentation, slide_ids: list[str] | None = None) -> list[ValidationIssue]:
    """Verify every shape on every slide fits within the slide canvas."""
    issues: list[ValidationIssue] = []
    width, height = presentation.slide_width, presentation.slide_height
    for index, slide in enumerate(presentation.slides):
        slide_id = slide_ids[index] if slide_ids and index < len(slide_ids) else f"slide_{index + 1:03d}"
        for shape in slide.shapes:
            if (
                shape.left < 0
                or shape.top < 0
                or shape.left + shape.width > width
                or shape.top + shape.height > height
            ):
                issues.append(
                    ValidationIssue(
                        code="off-canvas",
                        severity="error",
                        slide_id=slide_id,
                        path=json_pointer("slides", index),
                        message=f"Shape {shape.shape_id} on {slide_id} extends beyond the slide canvas.",
                        suggestion="Adjust layout coordinates or aspect ratio.",
                    )
                )
    return issues


__all__ = [
    "LATEX_REPLACEMENTS",
    "SUBSCRIPT",
    "SUPERSCRIPT",
    "ValidationIssue",
    "convert_latex",
    "find_unsupported_latex_commands",
    "latex_to_display",
    "validate_content",
    "validate_geometry",
    "validate_ir_issues",
    "validate_presentation_ir",
]
