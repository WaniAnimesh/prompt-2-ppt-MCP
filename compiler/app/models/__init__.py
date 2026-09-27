from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


SUPPORTED_SLIDE_TYPES = {
    "title", "section", "concept", "bullets", "two_column",
    "equation_explanation", "comparison", "chart", "process",
    "worked_example", "exercise", "summary",
}


def _hex_color(value: str, field_name: str) -> str:
    normalized = str(value).strip().lstrip("#").upper()
    if len(normalized) != 6 or any(ch not in "0123456789ABCDEF" for ch in normalized):
        raise ValueError(f"theme.{field_name} must be a six-digit hex color")
    return normalized


@dataclass(frozen=True)
class ThemeSpec:
    aspect_ratio: str = "16:9"
    background: str = "F7F7F2"
    surface: str = "FFFFFF"
    primary: str = "17324D"
    accent: str = "F97316"
    secondary: str = "2A9D8F"
    text: str = "17212B"
    muted: str = "66717E"
    title_font: str = "Aptos Display"
    body_font: str = "Aptos"

    @classmethod
    def from_dict(cls, data: dict | None) -> "ThemeSpec":
        data = data or {}
        aspect_ratio = data.get("aspect_ratio", "16:9")
        if aspect_ratio not in {"16:9", "4:3"}:
            raise ValueError("theme.aspect_ratio must be '16:9' or '4:3'")
        defaults = cls()
        colors = {name: _hex_color(data.get(name, getattr(defaults, name)), name)
                  for name in ("background", "surface", "primary", "accent", "secondary", "text", "muted")}
        return cls(
            aspect_ratio=aspect_ratio,
            **colors,
            title_font=str(data.get("title_font", defaults.title_font)),
            body_font=str(data.get("body_font", defaults.body_font)),
        )

    def to_dict(self) -> dict[str, str]:
        result = {name: f"#{getattr(self, name)}" for name in
                  ("background", "surface", "primary", "accent", "secondary", "text", "muted")}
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

    @classmethod
    def from_dict(cls, data: dict[str, Any], index: int) -> "SlideSpec":
        if not isinstance(data, dict):
            raise ValueError(f"slides[{index}] must be an object")
        slide_id, slide_type, title = (str(data.get(key, "")).strip() for key in ("id", "type", "title"))
        if not slide_id or not re.fullmatch(r"[A-Za-z0-9_-]+", slide_id):
            raise ValueError(f"slides[{index}].id is required")
        if slide_type not in SUPPORTED_SLIDE_TYPES:
            raise ValueError(f"slides[{index}].type is unsupported: {slide_type}")
        if not title:
            raise ValueError(f"slides[{index}].title is required")
        values: dict[str, list] = {}
        for name in ("content", "bullets", "columns", "equations", "steps", "sources"):
            value = data.get(name, [])
            if not isinstance(value, list):
                raise ValueError(f"slides[{index}].{name} must be a list")
            values[name] = value
        path = f"slides[{index}]"
        for item_index, item in enumerate(values["content"]):
            if not isinstance(item, dict) or not str(item.get("type", "")).strip() or not str(item.get("text", "")).strip():
                raise ValueError(f"{path}.content[{item_index}] requires non-empty type and text")
        for name in ("bullets", "steps", "sources"):
            if any(not isinstance(item, str) or not item.strip() for item in values[name]):
                raise ValueError(f"{path}.{name} entries must be non-empty strings")
        if len(values["columns"]) > 2:
            raise ValueError(f"{path}.columns must contain at most two columns")
        for item_index, item in enumerate(values["columns"]):
            if not isinstance(item, dict) or not str(item.get("heading", "")).strip():
                raise ValueError(f"{path}.columns[{item_index}].heading is required")
            text = item.get("text")
            bullets = item.get("bullets")
            if bullets is not None and (not isinstance(bullets, list) or any(not isinstance(x, str) or not x.strip() for x in bullets)):
                raise ValueError(f"{path}.columns[{item_index}].bullets must contain non-empty strings")
            if not (str(text or "").strip() or bullets):
                raise ValueError(f"{path}.columns[{item_index}] requires text or bullets")
        for item_index, item in enumerate(values["equations"]):
            if not isinstance(item, dict) or not str(item.get("latex", "")).strip():
                raise ValueError(f"{path}.equations[{item_index}].latex is required")
        chart = data.get("chart")
        if chart is not None:
            if not isinstance(chart, dict) or chart.get("type", "column") not in {"column", "line"}:
                raise ValueError(f"{path}.chart must use column or line format")
            categories, series = chart.get("categories"), chart.get("series")
            if not isinstance(categories, list) or not categories or not isinstance(series, list) or not series:
                raise ValueError(f"{path}.chart requires non-empty categories and series")
            for series_index, item in enumerate(series):
                if not isinstance(item, dict) or not str(item.get("name", "")).strip():
                    raise ValueError(f"{path}.chart.series[{series_index}].name is required")
                numbers = item.get("values")
                if not isinstance(numbers, list) or len(numbers) != len(categories) or not all(isinstance(x, (int, float)) for x in numbers):
                    raise ValueError(f"{path}.chart.series[{series_index}].values must be numeric and match categories")
        slide = cls(
            id=slide_id, type=slide_type, title=title,
            subtitle=str(data.get("subtitle", "")), content=values["content"],
            bullets=[str(x) for x in values["bullets"]], columns=values["columns"],
            equations=values["equations"], chart=chart,
            steps=[str(x) for x in values["steps"]], problem=str(data.get("problem", "")),
            answer=str(data.get("answer", "")), prompt=str(data.get("prompt", "")),
            sources=[str(x) for x in values["sources"]], notes=str(data.get("notes", "")),
        )
        if slide.type == "concept" and not (slide.subtitle or slide.content or slide.bullets):
            raise ValueError(f"{slide.id} concept requires subtitle, content, or bullets")
        if slide.type == "bullets" and not slide.bullets:
            raise ValueError(f"{slide.id} bullets slide requires bullets")
        if slide.type in {"two_column", "comparison"} and len(slide.columns) != 2:
            raise ValueError(f"{slide.id} {slide.type} requires exactly two populated columns")
        if slide.type == "equation_explanation" and not slide.equations:
            raise ValueError(f"{slide.id} requires at least one equation")
        if slide.type == "chart":
            if not slide.chart:
                raise ValueError(f"{slide.id} requires chart data")
            if not slide.sources and not any(word in slide.notes.lower() for word in ("illustrative", "synthetic")):
                raise ValueError(f"{slide.id} chart requires a source or illustrative/synthetic note")
        if slide.type == "process" and len(slide.steps) < 2:
            raise ValueError(f"{slide.id} requires at least two process steps")
        if slide.type == "worked_example" and (not slide.problem or not slide.steps or not slide.answer):
            raise ValueError(f"{slide.id} worked_example requires problem, steps, and answer")
        if slide.type == "exercise" and not slide.prompt:
            raise ValueError(f"{slide.id} exercise requires a prompt")
        if slide.type == "summary" and not (slide.bullets or slide.content):
            raise ValueError(f"{slide.id} summary requires bullets or content")
        return slide

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {"id": self.id, "type": self.type, "title": self.title}
        for name in ("subtitle", "content", "bullets", "columns", "equations", "chart",
                     "steps", "problem", "answer", "prompt", "sources", "notes"):
            value = getattr(self, name)
            if value not in (None, "", []):
                result[name] = value
        return result


@dataclass
class PresentationSpec:
    title: str
    audience: str
    language: str
    slides: list[SlideSpec]
    theme: ThemeSpec = field(default_factory=ThemeSpec)
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PresentationSpec":
        if not isinstance(data, dict):
            raise ValueError("The presentation IR must be a JSON object")
        metadata = data.get("presentation", {})
        if not isinstance(metadata, dict):
            raise ValueError("presentation must be an object")
        title = str(metadata.get("title", "")).strip()
        audience = str(metadata.get("audience", "")).strip()
        if not title or not audience:
            raise ValueError("presentation.title and presentation.audience are required")
        raw_slides = data.get("slides")
        if not isinstance(raw_slides, list) or not raw_slides:
            raise ValueError("slides must be a non-empty list")
        slides = [SlideSpec.from_dict(item, index) for index, item in enumerate(raw_slides)]
        ids = [slide.id for slide in slides]
        if len(ids) != len(set(ids)):
            raise ValueError("slide ids must be unique")
        if slides[0].type != "title":
            raise ValueError("the first slide must be a title slide")
        if slides[-1].type not in {"summary", "exercise"}:
            raise ValueError("the final slide must be a summary or exercise")
        requested = metadata.get("slide_count")
        if requested is not None and requested != len(slides):
            raise ValueError(f"presentation.slide_count is {requested}, but {len(slides)} slides were supplied")
        sources = data.get("sources", {})
        if not isinstance(sources, dict):
            raise ValueError("sources must be an object keyed by source id")
        for source_id, source in sources.items():
            if not isinstance(source_id, str) or not source_id.strip() or not isinstance(source, dict) or not str(source.get("title", "")).strip():
                raise ValueError("each source requires a non-empty string id and title")
        for slide in slides:
            missing = [source_id for source_id in slide.sources if source_id not in sources]
            if missing:
                raise ValueError(f"{slide.id} references missing sources: {', '.join(missing)}")
        return cls(title, audience, str(metadata.get("language", "English")), slides,
                   ThemeSpec.from_dict(data.get("theme")), sources)

    @classmethod
    def load(cls, path: str | Path) -> "PresentationSpec":
        with Path(path).open("r", encoding="utf-8") as handle:
            return cls.from_dict(json.load(handle))

    def to_dict(self) -> dict[str, Any]:
        return {
            "presentation": {"title": self.title, "audience": self.audience,
                             "slide_count": len(self.slides), "language": self.language},
            "theme": self.theme.to_dict(), "slides": [slide.to_dict() for slide in self.slides],
            "sources": self.sources,
        }


__all__ = ["PresentationSpec", "SlideSpec", "ThemeSpec", "SUPPORTED_SLIDE_TYPES"]
