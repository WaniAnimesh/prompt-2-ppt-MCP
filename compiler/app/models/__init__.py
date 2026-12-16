from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..limits import (
    MAX_AGENDA_ITEMS,
    MAX_IMAGE_BYTES,
    MAX_SLIDES,
    MAX_TABLE_COLS,
    MAX_TABLE_ROWS,
    MIN_SLIDES,
    SCHEMA_VERSION,
    SLIDE_CAPACITIES,
    SUPPORTED_ASPECT_RATIOS,
    SUPPORTED_CHART_TYPES,
    SUPPORTED_IMAGE_MIME_TYPES,
    SUPPORTED_SLIDE_TYPES as _SUPPORTED_SLIDE_TYPES_TUPLE,
)

SUPPORTED_SLIDE_TYPES = set(_SUPPORTED_SLIDE_TYPES_TUPLE)
SLIDE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
HEX_COLOR_PATTERN = re.compile(r"^#?[0-9A-Fa-f]{6}$")
REMOTE_URL_RE = re.compile(r"^\s*https?://", re.IGNORECASE)
CALLOUT_TONES = frozenset({"info", "warning", "tip", "definition"})


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _hex_color(value: Any, field_name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"theme.{field_name} must be a six-digit hex color string")
    normalized = value.strip().lstrip("#").upper()
    if len(normalized) != 6 or any(ch not in "0123456789ABCDEF" for ch in normalized):
        raise ValueError(f"theme.{field_name} must be a six-digit hex color")
    return normalized


@dataclass(frozen=True)
class ThemeSpec:
    """Color and typography theme. Default palette passes WCAG AA (4.5:1 normal, 3:1 large)."""

    aspect_ratio: str = "16:9"
    background: str = "F7F7F2"
    surface: str = "FFFFFF"
    primary: str = "17324D"
    accent: str = "B43D0A"
    secondary: str = "176B61"
    text: str = "17212B"
    muted: str = "55606C"
    title_font: str = "Aptos Display"
    body_font: str = "Aptos"

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ThemeSpec":
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ValueError(f"theme must be an object, got {type(data).__name__}")
        aspect_ratio = data.get("aspect_ratio", "16:9")
        if not isinstance(aspect_ratio, str) or aspect_ratio not in SUPPORTED_ASPECT_RATIOS:
            raise ValueError("theme.aspect_ratio must be '16:9' or '4:3'")
        defaults = cls()
        colors = {
            name: _hex_color(data.get(name, getattr(defaults, name)), name)
            for name in ("background", "surface", "primary", "accent", "secondary", "text", "muted")
        }
        title_font = data.get("title_font", defaults.title_font)
        body_font = data.get("body_font", defaults.body_font)
        if not isinstance(title_font, str) or not title_font.strip():
            raise ValueError("theme.title_font must be a non-empty string")
        if not isinstance(body_font, str) or not body_font.strip():
            raise ValueError("theme.body_font must be a non-empty string")
        return cls(
            aspect_ratio=aspect_ratio,
            **colors,
            title_font=title_font.strip(),
            body_font=body_font.strip(),
        )

    def to_dict(self) -> dict[str, str]:
        result = {
            name: f"#{getattr(self, name)}"
            for name in ("background", "surface", "primary", "accent", "secondary", "text", "muted")
        }
        result.update(aspect_ratio=self.aspect_ratio, title_font=self.title_font, body_font=self.body_font)
        return result


@dataclass
class SlideSpec:
    id: str
    type: str
    title: str
    subtitle: str = ""
    content: list[dict[str, Any]] = field(default_factory=list)
    bullets: list[str] = field(default_factory=list)
    columns: list[dict[str, Any]] = field(default_factory=list)
    equations: list[dict[str, Any]] = field(default_factory=list)
    chart: dict[str, Any] | None = None
    steps: list[str] = field(default_factory=list)
    problem: str = ""
    answer: str = ""
    prompt: str = ""
    sources: list[str] = field(default_factory=list)
    notes: str = ""
    # Content model v2 fields
    image: dict[str, Any] | None = None
    table: dict[str, Any] | None = None
    code: dict[str, Any] | None = None
    callout: dict[str, Any] | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any], index: int) -> "SlideSpec":
        if not isinstance(data, dict):
            raise ValueError(f"slides[{index}] must be an object")
        raw_id = data.get("id", "")
        raw_type = data.get("type", "")
        raw_title = data.get("title", "")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise ValueError(f"slides[{index}].id is required")
        slide_id = raw_id.strip()
        if not SLIDE_ID_PATTERN.fullmatch(slide_id):
            raise ValueError(
                f"slides[{index}].id must contain only letters, digits, underscores, and hyphens (got {slide_id!r})"
            )
        if not isinstance(raw_type, str) or not raw_type.strip():
            raise ValueError(f"slides[{index}].type is required")
        slide_type = raw_type.strip()
        if slide_type not in SUPPORTED_SLIDE_TYPES:
            raise ValueError(f"slides[{index}].type is unsupported: {slide_type}")
        if not isinstance(raw_title, str) or not raw_title.strip():
            raise ValueError(f"slides[{index}].title is required")
        title = raw_title.strip()

        values: dict[str, list[Any]] = {}
        for name in ("content", "bullets", "columns", "equations", "steps", "sources"):
            value = data.get(name, [])
            if value is None:
                value = []
            if not isinstance(value, list):
                raise ValueError(f"slides[{index}].{name} must be a list")
            values[name] = value

        path = f"slides[{index}]"
        for item_index, item in enumerate(values["content"]):
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("type"), str)
                or not item["type"].strip()
                or not isinstance(item.get("text"), str)
                or not item["text"].strip()
            ):
                raise ValueError(f"{path}.content[{item_index}] requires non-empty type and text")

        for name in ("bullets", "steps", "sources"):
            if any(not isinstance(item, str) or not item.strip() for item in values[name]):
                raise ValueError(f"{path}.{name} entries must be non-empty strings")

        if len(values["sources"]) != len(set(values["sources"])):
            raise ValueError(f"{path}.sources must not contain duplicate source ids")

        if len(values["columns"]) > 2:
            raise ValueError(f"{path}.columns must contain at most two columns")
        for item_index, item in enumerate(values["columns"]):
            if not isinstance(item, dict) or not isinstance(item.get("heading"), str) or not item["heading"].strip():
                raise ValueError(f"{path}.columns[{item_index}].heading is required")
            text = item.get("text")
            bullets = item.get("bullets")
            if text is not None and (not isinstance(text, str) or not text.strip()):
                raise ValueError(f"{path}.columns[{item_index}].text must be a non-empty string")
            if bullets is not None and (
                not isinstance(bullets, list)
                or not bullets
                or any(not isinstance(x, str) or not x.strip() for x in bullets)
            ):
                raise ValueError(f"{path}.columns[{item_index}].bullets must contain non-empty strings")
            if not ((isinstance(text, str) and text.strip()) or bullets):
                raise ValueError(f"{path}.columns[{item_index}] requires text or bullets")

        for item_index, item in enumerate(values["equations"]):
            if not isinstance(item, dict) or not isinstance(item.get("latex"), str) or not item["latex"].strip():
                raise ValueError(f"{path}.equations[{item_index}].latex is required")

        chart = data.get("chart")
        if chart is not None:
            if not isinstance(chart, dict) or chart.get("type", "column") not in SUPPORTED_CHART_TYPES:
                raise ValueError(f"{path}.chart must use one of {', '.join(SUPPORTED_CHART_TYPES)}")
            categories, series = chart.get("categories"), chart.get("series")
            if not isinstance(categories, list) or not categories or not isinstance(series, list) or not series:
                raise ValueError(f"{path}.chart requires non-empty categories and series")
            for cat_index, cat in enumerate(categories):
                if isinstance(cat, bool) or not isinstance(cat, (str, int, float)):
                    raise ValueError(f"{path}.chart.categories[{cat_index}] must be a string or number")
                if isinstance(cat, float) and not math.isfinite(cat):
                    raise ValueError(f"{path}.chart.categories[{cat_index}] must be finite")
            for series_index, item in enumerate(series):
                if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip():
                    raise ValueError(f"{path}.chart.series[{series_index}].name is required")
                numbers = item.get("values")
                if (
                    not isinstance(numbers, list)
                    or len(numbers) != len(categories)
                    or not all(_is_finite_number(x) for x in numbers)
                ):
                    raise ValueError(
                        f"{path}.chart.series[{series_index}].values must be finite numbers matching categories"
                    )

        # Content model v2: image
        image = data.get("image")
        if image is not None:
            if not isinstance(image, dict):
                raise ValueError(f"{path}.image must be an object")
            if isinstance(image.get("url"), str) and image["url"].strip():
                raise ValueError(f"{path}.image.url remote URLs are disallowed")
            b64 = image.get("data_base64")
            if isinstance(b64, str) and REMOTE_URL_RE.match(b64):
                raise ValueError(f"{path}.image.data_base64 remote URLs are disallowed")
            mime = image.get("mime_type")
            alt = image.get("alt_text")
            if not isinstance(alt, str) or not alt.strip():
                raise ValueError(f"{path}.image.alt_text is required")
            if not isinstance(mime, str) or mime.lower() not in SUPPORTED_IMAGE_MIME_TYPES:
                raise ValueError(f"{path}.image.mime_type must be one of {', '.join(SUPPORTED_IMAGE_MIME_TYPES)}")
            if not isinstance(b64, str) or not b64.strip():
                raise ValueError(f"{path}.image.data_base64 is required")
            try:
                decoded = base64.b64decode(b64.strip(), validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ValueError(f"{path}.image.data_base64 is not valid base64: {exc}") from exc
            if not decoded or len(decoded) > MAX_IMAGE_BYTES:
                raise ValueError(f"{path}.image exceeds size limit ({MAX_IMAGE_BYTES} bytes)")

        # Content model v2: table
        table = data.get("table")
        if table is not None:
            if not isinstance(table, dict):
                raise ValueError(f"{path}.table must be an object")
            headers = table.get("headers")
            rows = table.get("rows")
            if not isinstance(headers, list) or not headers or any(not isinstance(h, str) or not h.strip() for h in headers):
                raise ValueError(f"{path}.table.headers must be a non-empty list of strings")
            if len(headers) > MAX_TABLE_COLS:
                raise ValueError(f"{path}.table supports at most {MAX_TABLE_COLS} columns")
            if not isinstance(rows, list) or not rows:
                raise ValueError(f"{path}.table.rows must be a non-empty list of rows")
            if len(rows) > MAX_TABLE_ROWS:
                raise ValueError(f"{path}.table supports at most {MAX_TABLE_ROWS} rows")
            for r_idx, row in enumerate(rows):
                if not isinstance(row, list) or len(row) != len(headers):
                    raise ValueError(f"{path}.table.rows[{r_idx}] must match header count ({len(headers)})")

        # Content model v2: code
        code = data.get("code")
        if code is not None:
            if not isinstance(code, dict) or not isinstance(code.get("source"), str) or not code["source"].strip():
                raise ValueError(f"{path}.code.source must be a non-empty string")

        # Content model v2: callout
        callout = data.get("callout")
        if callout is not None:
            if not isinstance(callout, dict) or not isinstance(callout.get("text"), str) or not callout["text"].strip():
                raise ValueError(f"{path}.callout.text must be a non-empty string")
            tone = callout.get("tone")
            if tone is not None and (not isinstance(tone, str) or tone not in CALLOUT_TONES):
                raise ValueError(f"{path}.callout.tone must be one of {', '.join(sorted(CALLOUT_TONES))}")

        str_fields: dict[str, str] = {}
        for field_name in ("subtitle", "problem", "answer", "prompt", "notes"):
            raw_val = data.get(field_name, "")
            if raw_val is None:
                raw_val = ""
            if not isinstance(raw_val, str):
                raise ValueError(f"{path}.{field_name} must be a string")
            str_fields[field_name] = raw_val

        slide = cls(
            id=slide_id,
            type=slide_type,
            title=title,
            subtitle=str_fields["subtitle"],
            content=values["content"],
            bullets=[str(x) for x in values["bullets"]],
            columns=values["columns"],
            equations=values["equations"],
            chart=chart,
            steps=[str(x) for x in values["steps"]],
            problem=str_fields["problem"],
            answer=str_fields["answer"],
            prompt=str_fields["prompt"],
            sources=[str(x) for x in values["sources"]],
            notes=str_fields["notes"],
            image=image,
            table=table,
            code=code,
            callout=callout,
        )

        # Slide-type required fields and capacity enforcement
        if slide.type == "concept":
            if not (slide.subtitle or slide.content or slide.bullets):
                raise ValueError(f"{slide.id} concept requires subtitle, content, or bullets")
            paragraphs = [str(item["text"]) for item in slide.content if isinstance(item, dict) and item.get("text")]
            side_items = paragraphs[1:] if len(paragraphs) > 1 else slide.bullets
            max_side = SLIDE_CAPACITIES["concept"]["max_side_items"]
            if len(side_items) > max_side:
                raise ValueError(f"{slide.id} concept shows at most {max_side} side items (got {len(side_items)})")
        if slide.type == "bullets" and not slide.bullets:
            raise ValueError(f"{slide.id} bullets slide requires bullets")
        if slide.type in {"two_column", "comparison"} and len(slide.columns) != 2:
            raise ValueError(f"{slide.id} {slide.type} requires exactly two populated columns")
        if slide.type == "equation_explanation":
            if not slide.equations:
                raise ValueError(f"{slide.id} requires at least one equation")
            max_eq = SLIDE_CAPACITIES["equation_explanation"]["max_equations"]
            if len(slide.equations) > max_eq:
                raise ValueError(
                    f"{slide.id} equation_explanation shows at most {max_eq} equation (got {len(slide.equations)})"
                )
        if slide.type == "chart":
            if not slide.chart:
                raise ValueError(f"{slide.id} requires chart data")
            if not slide.sources and not any(word in slide.notes.lower() for word in ("illustrative", "synthetic")):
                raise ValueError(f"{slide.id} chart requires a source or illustrative/synthetic note")
        if slide.type == "process":
            min_steps = SLIDE_CAPACITIES["process"]["min_steps"]
            max_steps = SLIDE_CAPACITIES["process"]["max_steps"]
            if len(slide.steps) < min_steps:
                raise ValueError(f"{slide.id} requires at least {min_steps} process steps")
            if len(slide.steps) > max_steps:
                raise ValueError(f"{slide.id} process shows at most {max_steps} steps (got {len(slide.steps)})")
        if slide.type == "worked_example" and (not slide.problem or not slide.steps or not slide.answer):
            raise ValueError(f"{slide.id} worked_example requires problem, steps, and answer")
        if slide.type == "exercise" and not slide.prompt:
            raise ValueError(f"{slide.id} exercise requires a prompt")
        if slide.type == "summary":
            if not (slide.bullets or slide.content):
                raise ValueError(f"{slide.id} summary requires bullets or content")
            paragraphs = [str(item["text"]) for item in slide.content if isinstance(item, dict) and item.get("text")]
            items = slide.bullets or paragraphs
            max_items = SLIDE_CAPACITIES["summary"]["max_items"]
            if len(items) > max_items:
                raise ValueError(f"{slide.id} summary shows at most {max_items} items (got {len(items)})")
        if slide.type == "image" and not slide.image:
            raise ValueError(f"{slide.id} image slide requires image data")
        if slide.type == "table" and not slide.table:
            raise ValueError(f"{slide.id} table slide requires table data")
        if slide.type == "code" and not slide.code:
            raise ValueError(f"{slide.id} code slide requires code data")
        if slide.type == "callout" and not (slide.callout or slide.subtitle or slide.content or slide.bullets):
            raise ValueError(f"{slide.id} callout slide requires callout, subtitle, content, or bullets")
        if slide.type == "agenda":
            items = slide.bullets or slide.steps
            if not items:
                raise ValueError(f"{slide.id} agenda slide requires bullets or steps")
            if len(items) > MAX_AGENDA_ITEMS:
                raise ValueError(f"{slide.id} agenda shows at most {MAX_AGENDA_ITEMS} items (got {len(items)})")
        return slide

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"id": self.id, "type": self.type, "title": self.title}
        for name in (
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
            "image",
            "table",
            "code",
            "callout",
        ):
            value = getattr(self, name)
            if value not in (None, "", []):
                result[name] = value
        return result

    def content_hash(self) -> str:
        """Return deterministic SHA-256 hash of this slide's canonical JSON representation."""
        encoded = json.dumps(self.to_dict(), sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


@dataclass
class PresentationSpec:
    title: str
    audience: str
    language: str
    slides: list[SlideSpec]
    theme: ThemeSpec = field(default_factory=ThemeSpec)
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    schema_version: int = SCHEMA_VERSION
    author: str = ""
    include_references_slide: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PresentationSpec":
        if not isinstance(data, dict):
            raise ValueError("The presentation IR must be a JSON object")
        raw_sv = data.get("schema_version", SCHEMA_VERSION)
        if not _is_int(raw_sv) or raw_sv != SCHEMA_VERSION:
            raise ValueError(f"schema_version must be integer {SCHEMA_VERSION}")
        metadata = data.get("presentation")
        if not isinstance(metadata, dict):
            raise ValueError("presentation must be an object")
        raw_title = metadata.get("title", "")
        raw_audience = metadata.get("audience", "")
        if not isinstance(raw_title, str) or not raw_title.strip() or not isinstance(raw_audience, str) or not raw_audience.strip():
            raise ValueError("presentation.title and presentation.audience are required")
        title = raw_title.strip()
        audience = raw_audience.strip()
        raw_language = metadata.get("language", "English")
        if not isinstance(raw_language, str) or not raw_language.strip():
            raise ValueError("presentation.language must be a non-empty string")
        raw_author = metadata.get("author", "")
        if raw_author is None:
            raw_author = ""
        if not isinstance(raw_author, str):
            raise ValueError("presentation.author must be a string")
        raw_include_refs = metadata.get("include_references_slide", False)
        if not isinstance(raw_include_refs, bool):
            raise ValueError("presentation.include_references_slide must be a boolean")

        raw_slides = data.get("slides")
        if not isinstance(raw_slides, list) or len(raw_slides) < MIN_SLIDES:
            raise ValueError("slides must be a non-empty list")
        if len(raw_slides) > MAX_SLIDES:
            raise ValueError(f"slides cannot exceed {MAX_SLIDES} (got {len(raw_slides)})")
        slides = [SlideSpec.from_dict(item, index) for index, item in enumerate(raw_slides)]
        ids = [slide.id for slide in slides]
        if len(ids) != len(set(ids)):
            raise ValueError("slide ids must be unique")
        if slides[0].type != "title":
            raise ValueError("the first slide must be a title slide")
        if slides[-1].type not in {"summary", "exercise"}:
            raise ValueError("the final slide must be a summary or exercise")
        if "slide_count" not in metadata or metadata["slide_count"] is None:
            raise ValueError("presentation.slide_count is required")
        requested = metadata["slide_count"]
        if not _is_int(requested):
            raise ValueError(f"presentation.slide_count must be an integer, got {type(requested).__name__}")
        if requested != len(slides):
            raise ValueError(f"presentation.slide_count is {requested}, but {len(slides)} slides were supplied")
        sources = data.get("sources", {})
        if sources is None:
            sources = {}
        if not isinstance(sources, dict):
            raise ValueError("sources must be an object keyed by source id")
        for source_id, source in sources.items():
            if (
                not isinstance(source_id, str)
                or not source_id.strip()
                or not isinstance(source, dict)
                or not isinstance(source.get("title"), str)
                or not source["title"].strip()
            ):
                raise ValueError("each source requires a non-empty string id and title")
        for slide in slides:
            missing = [source_id for source_id in slide.sources if source_id not in sources]
            if missing:
                raise ValueError(f"{slide.id} references missing sources: {', '.join(missing)}")
        return cls(
            title=title,
            audience=audience,
            language=raw_language.strip(),
            slides=slides,
            theme=ThemeSpec.from_dict(data.get("theme")),
            sources=sources,
            schema_version=raw_sv,
            author=raw_author.strip(),
            include_references_slide=raw_include_refs,
        )

    @classmethod
    def load(cls, path: str | Path) -> "PresentationSpec":
        with Path(path).open("r", encoding="utf-8") as handle:
            return cls.from_dict(json.load(handle))

    def slide_hashes(self) -> dict[str, str]:
        """Return deterministic SHA-256 hashes keyed by slide_id."""
        return {slide.id: slide.content_hash() for slide in self.slides}

    def to_dict(self) -> dict[str, Any]:
        pres_meta: dict[str, Any] = {
            "title": self.title,
            "audience": self.audience,
            "slide_count": len(self.slides),
            "language": self.language,
        }
        if self.author:
            pres_meta["author"] = self.author
        if self.include_references_slide:
            pres_meta["include_references_slide"] = True
        return {
            "schema_version": self.schema_version,
            "presentation": pres_meta,
            "theme": self.theme.to_dict(),
            "slides": [slide.to_dict() for slide in self.slides],
            "sources": self.sources,
        }


__all__ = [
    "CALLOUT_TONES",
    "HEX_COLOR_PATTERN",
    "PresentationSpec",
    "REMOTE_URL_RE",
    "SLIDE_ID_PATTERN",
    "SUPPORTED_SLIDE_TYPES",
    "SlideSpec",
    "ThemeSpec",
]
