"""Single source of truth for LectureForge contract limits, layout rules, and slide capacities."""
from __future__ import annotations

from typing import Any

SCHEMA_VERSION: int = 1
RENDERER_PROFILE: str = "template_v2"
SUPPORTED_RENDERER_PROFILES: tuple[str, ...] = ("template_v2", "structured_v1", "legacy_v1")
LIMITS_URI: str = "lectureforge://limits"

# Deck-level hard limits
MIN_SLIDES: int = 1
MAX_SLIDES: int = 100
MAX_ISSUES: int = 25
MAX_IR_BYTES: int = 5 * 1024 * 1024  # 5 MiB
MAX_IMAGE_BYTES: int = 2 * 1024 * 1024  # 2 MiB decoded image limit

# Service / storage limits (defaults; may be overridden via env in mcp_service)
MAX_VERSIONS_PER_PROJECT: int = 100
MAX_PROJECTS_PER_USER: int = 200
MAX_TENANT_SERVICES: int = 64
RENDER_TIMEOUT_SECONDS: int = 60

# Fit engine and WCAG contrast thresholds (ENH-02)
FIT_WARNING_RATIO: float = 0.90
FIT_ERROR_RATIO: float = 1.00
WCAG_NORMAL_TEXT_MIN_RATIO: float = 4.5
WCAG_LARGE_TEXT_MIN_RATIO: float = 3.0

# Text length limits (hard limits) and soft warning thresholds
WARN_TITLE_CHARS: int = 72
WARN_BULLETS_COUNT: int = 6

MAX_TITLE_CHARS: int = 300
MAX_SUBTITLE_CHARS: int = 600
MAX_BULLET_CHARS: int = 1000
MAX_TEXT_FIELD_CHARS: int = 4000
MAX_NOTES_CHARS: int = 10000
MAX_SOURCE_TITLE_CHARS: int = 500
MAX_EQUATION_LATEX_CHARS: int = 2000
MAX_CODE_CHARS: int = 4000
MAX_TABLE_COLS: int = 8
MAX_TABLE_ROWS: int = 12
MAX_AGENDA_ITEMS: int = 8

SUPPORTED_ASPECT_RATIOS: tuple[str, ...] = ("16:9", "4:3")
SUPPORTED_CHART_TYPES: tuple[str, ...] = (
    "column",
    "line",
    "horizontal_bar",
    "stacked_bar",
    "pie",
    "scatter",
)
SUPPORTED_IMAGE_MIME_TYPES: tuple[str, ...] = ("image/png", "image/jpeg", "image/jpg")
SUPPORTED_SLIDE_TYPES: tuple[str, ...] = (
    "title",
    "section",
    "concept",
    "bullets",
    "two_column",
    "equation_explanation",
    "comparison",
    "chart",
    "process",
    "worked_example",
    "exercise",
    "summary",
    # Content model v2 (ENH-12 mid-term)
    "image",
    "table",
    "code",
    "callout",
    "agenda",
)

# Slide canvas dimensions in inches by aspect ratio
SLIDE_DIMENSIONS: dict[str, tuple[float, float]] = {
    "16:9": (13.333, 7.5),
    "4:3": (10.0, 7.5),
}

# Language -> BCP-47 locale and font fallback table (ENH-04 / ENH-12)
LANGUAGE_LOCALE_MAP: dict[str, str] = {
    "english": "en-US",
    "spanish": "es-ES",
    "french": "fr-FR",
    "german": "de-DE",
    "italian": "it-IT",
    "portuguese": "pt-BR",
    "dutch": "nl-NL",
    "japanese": "ja-JP",
    "chinese": "zh-CN",
    "korean": "ko-KR",
    "arabic": "ar-SA",
    "hindi": "hi-IN",
    "russian": "ru-RU",
}

LANGUAGE_FONT_MAP: dict[str, tuple[str, str]] = {
    "ja-JP": ("Yu Gothic UI", "Yu Gothic UI"),
    "zh-CN": ("Microsoft YaHei", "Microsoft YaHei"),
    "ko-KR": ("Malgun Gothic", "Malgun Gothic"),
    "ar-SA": ("Segoe UI", "Segoe UI"),
    "hi-IN": ("Nirmala UI", "Nirmala UI"),
}

# Unified per-slide-type layout rules (fractional box sizes, font sizes, min font sizes, max items)
SLIDE_LAYOUT_RULES: dict[str, dict[str, Any]] = {
    "title": {
        "boxes": {
            "title": {"fx": 0.069, "fy": 0.184, "fw": 0.818, "fh": 0.267, "font_pt": 42, "min_font_pt": 24},
            "subtitle": {"fx": 0.072, "fy": 0.473, "fw": 0.728, "fh": 0.140, "font_pt": 23, "min_font_pt": 16},
        },
        "max_items": None,
    },
    "section": {
        "boxes": {
            "title": {"fx": 0.063, "fy": 0.280, "fw": 0.840, "fh": 0.200, "font_pt": 38, "min_font_pt": 24},
            "subtitle": {"fx": 0.066, "fy": 0.500, "fw": 0.780, "fh": 0.140, "font_pt": 22, "min_font_pt": 16},
        },
        "max_items": None,
    },
    "concept": {
        "boxes": {
            "header_title": {"fx": 0.054, "fy": 0.038, "fw": 0.840, "fh": 0.100, "font_pt": 30, "min_font_pt": 18},
            "lead": {"fx": 0.059, "fy": 0.197, "fw": 0.559, "fh": 0.235, "font_pt": 21, "min_font_pt": 16},
            "callout": {"fx": 0.672, "fy": 0.269, "fw": 0.233, "fh": 0.427, "font_pt": 20, "min_font_pt": 15},
            "side_items": {"fx": 0.063, "fy": 0.445, "fw": 0.536, "fh": 0.420, "font_pt": 18, "min_font_pt": 14, "is_bullets": True},
        },
        "max_items": 4,
    },
    "bullets": {
        "boxes": {
            "header_title": {"fx": 0.054, "fy": 0.038, "fw": 0.840, "fh": 0.100, "font_pt": 30, "min_font_pt": 18},
            "bullets": {"fx": 0.084, "fy": 0.193, "fw": 0.818, "fh": 0.653, "font_pt": 21, "min_font_pt": 14, "is_bullets": True},
        },
        "max_items": None,
        "warn_items": WARN_BULLETS_COUNT,
    },
    "two_column": {
        "boxes": {
            "header_title": {"fx": 0.054, "fy": 0.038, "fw": 0.840, "fh": 0.100, "font_pt": 30, "min_font_pt": 18},
            "column_heading": {"fx": 0.075, "fy": 0.216, "fw": 0.386, "fh": 0.065, "font_pt": 20, "min_font_pt": 15},
            "column_body": {"fx": 0.079, "fy": 0.333, "fw": 0.379, "fh": 0.467, "font_pt": 17, "min_font_pt": 13, "is_bullets": True},
        },
        "max_items": 2,
    },
    "comparison": {
        "boxes": {
            "header_title": {"fx": 0.054, "fy": 0.038, "fw": 0.840, "fh": 0.100, "font_pt": 30, "min_font_pt": 18},
            "column_heading": {"fx": 0.075, "fy": 0.216, "fw": 0.386, "fh": 0.065, "font_pt": 20, "min_font_pt": 15},
            "column_body": {"fx": 0.079, "fy": 0.333, "fw": 0.379, "fh": 0.467, "font_pt": 17, "min_font_pt": 13, "is_bullets": True},
        },
        "max_items": 2,
    },
    "equation_explanation": {
        "boxes": {
            "header_title": {"fx": 0.054, "fy": 0.038, "fw": 0.840, "fh": 0.100, "font_pt": 30, "min_font_pt": 18},
            "equation": {"fx": 0.081, "fy": 0.236, "fw": 0.836, "fh": 0.133, "font_pt": 28, "min_font_pt": 16},
            "explanation": {"fx": 0.078, "fy": 0.467, "fw": 0.818, "fh": 0.380, "font_pt": 19, "min_font_pt": 14, "is_bullets": True},
        },
        "max_items": 1,
    },
    "chart": {
        "boxes": {
            "header_title": {"fx": 0.054, "fy": 0.038, "fw": 0.840, "fh": 0.100, "font_pt": 30, "min_font_pt": 18},
            "chart": {"fx": 0.062, "fy": 0.189, "fw": 0.876, "fh": 0.660, "font_pt": 11, "min_font_pt": 9},
        },
        "max_items": None,
    },
    "process": {
        "boxes": {
            "header_title": {"fx": 0.054, "fy": 0.038, "fw": 0.840, "fh": 0.100, "font_pt": 30, "min_font_pt": 18},
            "step_label": {"fx": 0.011, "fy": 0.447, "fw": 0.142, "fh": 0.160, "font_pt": 16, "min_font_pt": 12},
        },
        "max_items": 5,
    },
    "worked_example": {
        "boxes": {
            "header_title": {"fx": 0.054, "fy": 0.038, "fw": 0.840, "fh": 0.100, "font_pt": 30, "min_font_pt": 18},
            "problem": {"fx": 0.077, "fy": 0.200, "fw": 0.844, "fh": 0.100, "font_pt": 18, "min_font_pt": 14},
            "steps": {"fx": 0.075, "fy": 0.353, "fw": 0.555, "fh": 0.460, "font_pt": 17, "min_font_pt": 13, "is_bullets": True},
            "answer": {"fx": 0.679, "fy": 0.467, "fw": 0.221, "fh": 0.240, "font_pt": 21, "min_font_pt": 14},
        },
        "max_items": None,
    },
    "exercise": {
        "boxes": {
            "title": {"fx": 0.063, "fy": 0.160, "fw": 0.855, "fh": 0.135, "font_pt": 34, "min_font_pt": 20},
            "prompt": {"fx": 0.090, "fy": 0.360, "fw": 0.806, "fh": 0.280, "font_pt": 24, "min_font_pt": 16},
            "hints": {"fx": 0.075, "fy": 0.720, "fw": 0.833, "fh": 0.130, "font_pt": 15, "min_font_pt": 12},
        },
        "max_items": None,
    },
    "summary": {
        "boxes": {
            "header_title": {"fx": 0.054, "fy": 0.038, "fw": 0.840, "fh": 0.100, "font_pt": 30, "min_font_pt": 18},
            "item": {"fx": 0.122, "fy": 0.207, "fw": 0.784, "fh": 0.120, "font_pt": 21, "min_font_pt": 14},
        },
        "max_items": 4,
    },
    "image": {
        "boxes": {
            "header_title": {"fx": 0.054, "fy": 0.038, "fw": 0.840, "fh": 0.100, "font_pt": 30, "min_font_pt": 18},
            "caption": {"fx": 0.062, "fy": 0.800, "fw": 0.876, "fh": 0.100, "font_pt": 16, "min_font_pt": 12},
        },
        "max_items": None,
    },
    "table": {
        "boxes": {
            "header_title": {"fx": 0.054, "fy": 0.038, "fw": 0.840, "fh": 0.100, "font_pt": 30, "min_font_pt": 18},
        },
        "max_items": MAX_TABLE_ROWS,
    },
    "code": {
        "boxes": {
            "header_title": {"fx": 0.054, "fy": 0.038, "fw": 0.840, "fh": 0.100, "font_pt": 30, "min_font_pt": 18},
            "code": {"fx": 0.070, "fy": 0.220, "fw": 0.860, "fh": 0.620, "font_pt": 14, "min_font_pt": 10},
        },
        "max_items": None,
    },
    "callout": {
        "boxes": {
            "header_title": {"fx": 0.054, "fy": 0.038, "fw": 0.840, "fh": 0.100, "font_pt": 30, "min_font_pt": 18},
            "callout_body": {"fx": 0.100, "fy": 0.260, "fw": 0.800, "fh": 0.480, "font_pt": 22, "min_font_pt": 15},
        },
        "max_items": None,
    },
    "agenda": {
        "boxes": {
            "header_title": {"fx": 0.054, "fy": 0.038, "fw": 0.840, "fh": 0.100, "font_pt": 30, "min_font_pt": 18},
            "agenda_items": {"fx": 0.084, "fy": 0.200, "fw": 0.818, "fh": 0.660, "font_pt": 20, "min_font_pt": 14, "is_bullets": True},
        },
        "max_items": MAX_AGENDA_ITEMS,
    },
}

# Per-slide-type capacity constraints enforced by both validator and renderer.
SLIDE_CAPACITIES: dict[str, dict[str, Any]] = {
    "title": {
        "required_fields": ["title"],
        "notes": "Opening slide with title, optional subtitle, and audience footer.",
    },
    "section": {
        "required_fields": ["title"],
        "notes": "Section divider slide with title and optional subtitle.",
    },
    "concept": {
        "required_any_of": ["subtitle", "content", "bullets"],
        "max_side_items": 4,
        "notes": "Lead paragraph or subtitle with callout box and at most 4 side items.",
    },
    "bullets": {
        "required_fields": ["bullets"],
        "min_bullets": 1,
        "warn_bullets": WARN_BULLETS_COUNT,
        "notes": "Vertical bullet list (optional side image); more than 6 bullets triggers a dense-bullets warning.",
    },
    "two_column": {
        "required_fields": ["columns"],
        "min_columns": 2,
        "max_columns": 2,
        "notes": "Exactly 2 columns, each with heading and text or bullets.",
    },
    "comparison": {
        "required_fields": ["columns"],
        "min_columns": 2,
        "max_columns": 2,
        "notes": "Exactly 2 columns comparing two items.",
    },
    "equation_explanation": {
        "required_fields": ["equations"],
        "min_equations": 1,
        "max_equations": 1,
        "notes": "At most 1 equation displayed as native OMML with explanatory content or bullets.",
    },
    "chart": {
        "required_fields": ["chart"],
        "min_categories": 1,
        "min_series": 1,
        "supported_chart_types": list(SUPPORTED_CHART_TYPES),
        "requires_source_or_synthetic_note": True,
        "notes": "Column, line, horizontal_bar, stacked_bar, pie, or scatter chart with finite values.",
    },
    "process": {
        "required_fields": ["steps"],
        "min_steps": 2,
        "max_steps": 5,
        "notes": "Horizontal flow of 2 to 5 steps.",
    },
    "worked_example": {
        "required_fields": ["problem", "steps", "answer"],
        "min_steps": 1,
        "notes": "Problem banner, step list, and highlighted answer box.",
    },
    "exercise": {
        "required_fields": ["prompt"],
        "notes": "Student exercise prompt with optional hint bullets.",
    },
    "summary": {
        "required_any_of": ["bullets", "content"],
        "max_items": 4,
        "notes": "At most 4 numbered takeaway items (from bullets or content).",
    },
    "image": {
        "required_fields": ["image"],
        "notes": "Embedded base64 PNG/JPEG image with required alt_text (remote URLs blocked).",
    },
    "table": {
        "required_fields": ["table"],
        "max_columns": MAX_TABLE_COLS,
        "max_rows": MAX_TABLE_ROWS,
        "notes": "Native PowerPoint table with headers and up to 12 rows x 8 columns.",
    },
    "code": {
        "required_fields": ["code"],
        "max_code_chars": MAX_CODE_CHARS,
        "notes": "Styled monospace code block with optional language label.",
    },
    "callout": {
        "required_any_of": ["callout", "subtitle", "content", "bullets"],
        "notes": "Highlighted callout banner for key takeaways, definitions, or warnings.",
    },
    "agenda": {
        "required_any_of": ["bullets", "steps"],
        "max_items": MAX_AGENDA_ITEMS,
        "notes": "Numbered lecture agenda with up to 8 sections.",
    },
}

# Known fields per IR object for unknown-field detection (ENH-01).
ROOT_FIELDS: frozenset[str] = frozenset({"schema_version", "presentation", "theme", "slides", "sources"})
PRESENTATION_FIELDS: frozenset[str] = frozenset(
    {"title", "audience", "slide_count", "language", "author", "include_references_slide"}
)
THEME_FIELDS: frozenset[str] = frozenset(
    {
        "aspect_ratio",
        "background",
        "surface",
        "primary",
        "accent",
        "secondary",
        "text",
        "muted",
        "title_font",
        "body_font",
    }
)
SLIDE_FIELDS: frozenset[str] = frozenset(
    {
        "id",
        "type",
        "title",
        "subtitle",
        "content",
        "bullets",
        "columns",
        "equations",
        "chart",
        "steps",
        "problem",
        "answer",
        "prompt",
        "sources",
        "notes",
        # Content model v2 fields
        "image",
        "table",
        "code",
        "callout",
    }
)
COLUMN_FIELDS: frozenset[str] = frozenset({"heading", "text", "bullets"})
CHART_FIELDS: frozenset[str] = frozenset(
    {"type", "categories", "series", "x_axis_title", "y_axis_title", "data_labels", "number_format"}
)
CHART_SERIES_FIELDS: frozenset[str] = frozenset({"name", "values"})
IMAGE_FIELDS: frozenset[str] = frozenset({"data_base64", "mime_type", "alt_text", "caption", "url"})
TABLE_FIELDS: frozenset[str] = frozenset({"headers", "rows", "caption"})
CODE_FIELDS: frozenset[str] = frozenset({"source", "language", "caption"})
CALLOUT_FIELDS: frozenset[str] = frozenset({"heading", "text", "tone"})


def get_limits() -> dict[str, Any]:
    """Return a JSON-serializable dictionary of all contract and service limits."""
    return {
        "schema_version": SCHEMA_VERSION,
        "renderer_profile": RENDERER_PROFILE,
        "supported_renderer_profiles": list(SUPPORTED_RENDERER_PROFILES),
        "limits_uri": LIMITS_URI,
        "deck": {
            "min_slides": MIN_SLIDES,
            "max_slides": MAX_SLIDES,
            "max_issues_returned": MAX_ISSUES,
            "max_ir_bytes": MAX_IR_BYTES,
            "max_image_bytes": MAX_IMAGE_BYTES,
            "supported_aspect_ratios": list(SUPPORTED_ASPECT_RATIOS),
            "supported_slide_types": list(SUPPORTED_SLIDE_TYPES),
            "supported_chart_types": list(SUPPORTED_CHART_TYPES),
            "supported_image_mime_types": list(SUPPORTED_IMAGE_MIME_TYPES),
        },
        "text": {
            "warn_title_chars": WARN_TITLE_CHARS,
            "warn_bullets_count": WARN_BULLETS_COUNT,
            "max_title_chars": MAX_TITLE_CHARS,
            "max_subtitle_chars": MAX_SUBTITLE_CHARS,
            "max_bullet_chars": MAX_BULLET_CHARS,
            "max_text_field_chars": MAX_TEXT_FIELD_CHARS,
            "max_notes_chars": MAX_NOTES_CHARS,
            "max_source_title_chars": MAX_SOURCE_TITLE_CHARS,
            "max_equation_latex_chars": MAX_EQUATION_LATEX_CHARS,
            "max_code_chars": MAX_CODE_CHARS,
        },
        "fit": {
            "warning_ratio": FIT_WARNING_RATIO,
            "error_ratio": FIT_ERROR_RATIO,
            "wcag_normal_text_min_ratio": WCAG_NORMAL_TEXT_MIN_RATIO,
            "wcag_large_text_min_ratio": WCAG_LARGE_TEXT_MIN_RATIO,
            "note": "Text fit measurements are deterministic estimates based on Pillow font metrics.",
            "layout_rules": SLIDE_LAYOUT_RULES,
        },
        "service": {
            "max_versions_per_project": MAX_VERSIONS_PER_PROJECT,
            "max_projects_per_user": MAX_PROJECTS_PER_USER,
            "max_tenant_services": MAX_TENANT_SERVICES,
            "render_timeout_seconds": RENDER_TIMEOUT_SECONDS,
        },
        "slide_capacities": SLIDE_CAPACITIES,
    }


__all__ = [
    "CALLOUT_FIELDS",
    "CHART_FIELDS",
    "CHART_SERIES_FIELDS",
    "CODE_FIELDS",
    "COLUMN_FIELDS",
    "FIT_ERROR_RATIO",
    "FIT_WARNING_RATIO",
    "IMAGE_FIELDS",
    "LANGUAGE_FONT_MAP",
    "LANGUAGE_LOCALE_MAP",
    "LIMITS_URI",
    "MAX_AGENDA_ITEMS",
    "MAX_BULLET_CHARS",
    "MAX_CODE_CHARS",
    "MAX_EQUATION_LATEX_CHARS",
    "MAX_IMAGE_BYTES",
    "MAX_IR_BYTES",
    "MAX_ISSUES",
    "MAX_NOTES_CHARS",
    "MAX_PROJECTS_PER_USER",
    "MAX_SLIDES",
    "MAX_SOURCE_TITLE_CHARS",
    "MAX_SUBTITLE_CHARS",
    "MAX_TABLE_COLS",
    "MAX_TABLE_ROWS",
    "MAX_TENANT_SERVICES",
    "MAX_TEXT_FIELD_CHARS",
    "MAX_TITLE_CHARS",
    "MAX_VERSIONS_PER_PROJECT",
    "MIN_SLIDES",
    "PRESENTATION_FIELDS",
    "RENDERER_PROFILE",
    "RENDER_TIMEOUT_SECONDS",
    "ROOT_FIELDS",
    "SCHEMA_VERSION",
    "SLIDE_CAPACITIES",
    "SLIDE_DIMENSIONS",
    "SLIDE_FIELDS",
    "SLIDE_LAYOUT_RULES",
    "SUPPORTED_ASPECT_RATIOS",
    "SUPPORTED_CHART_TYPES",
    "SUPPORTED_IMAGE_MIME_TYPES",
    "SUPPORTED_RENDERER_PROFILES",
    "SUPPORTED_SLIDE_TYPES",
    "TABLE_FIELDS",
    "THEME_FIELDS",
    "WARN_BULLETS_COUNT",
    "WARN_TITLE_CHARS",
    "WCAG_LARGE_TEXT_MIN_RATIO",
    "WCAG_NORMAL_TEXT_MIN_RATIO",
    "get_limits",
]
