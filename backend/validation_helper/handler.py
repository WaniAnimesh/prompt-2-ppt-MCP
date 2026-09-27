from __future__ import annotations

import json
import os
import re
import time

SUPPORTED_SLIDE_TYPES = {
    "title", "section", "concept", "bullets", "two_column",
    "equation_explanation", "comparison", "chart", "process",
    "worked_example", "exercise", "summary",
}
LIST_FIELDS = ("content", "bullets", "columns", "equations", "steps", "sources")
OPTIONAL_FIELDS = ("subtitle", "chart", "problem", "answer", "prompt", "notes")
THEME_DEFAULTS = {
    "aspect_ratio": "16:9", "background": "#F7F7F2", "surface": "#FFFFFF",
    "primary": "#17324D", "accent": "#F97316", "secondary": "#2A9D8F",
    "text": "#17212B", "muted": "#66717E", "title_font": "Aptos Display", "body_font": "Aptos",
}


def _warning(warnings: list[dict], code: str, slide_id: str | None = None, **details) -> None:
    item = {"severity": "warning", "code": code, **details}
    if slide_id:
        item["slide_id"] = slide_id
    warnings.append(item)


def _string_list(value, path: str, repair: bool, warnings: list[dict], slide_id: str) -> list[str]:
    if repair and isinstance(value, str):
        value = [value]
        _warning(warnings, "normalized-list-field", slide_id, field=path.rsplit(".", 1)[-1])
    if not isinstance(value, list):
        raise ValueError(f"{path} must be a list")
    result: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{path}[{index}] must be a non-empty string")
        result.append(item.strip())
    return result


def _content_items(value, path: str, repair: bool, warnings: list[dict], slide_id: str) -> list[dict]:
    if repair and isinstance(value, str):
        value = [value]
        _warning(warnings, "normalized-list-field", slide_id, field="content")
    if not isinstance(value, list):
        raise ValueError(f"{path} must be a list")
    result: list[dict] = []
    for index, item in enumerate(value):
        if repair and isinstance(item, str) and item.strip():
            item = {"type": "paragraph", "text": item.strip()}
            _warning(warnings, "normalized-content-item", slide_id, index=index)
        if not isinstance(item, dict):
            raise ValueError(f"{path}[{index}] must be an object with type and text")
        item_type = str(item.get("type", "")).strip()
        text = str(item.get("text", "")).strip()
        if not item_type or not text:
            raise ValueError(f"{path}[{index}] requires non-empty type and text")
        result.append({"type": item_type, "text": text})
    return result


def _columns(value, path: str, repair: bool, warnings: list[dict], slide_id: str) -> list[dict]:
    if not isinstance(value, list):
        raise ValueError(f"{path} must be a list")
    if len(value) > 2:
        raise ValueError(f"{path} must contain at most two columns")
    result: list[dict] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise ValueError(f"{path}[{index}] must be an object")
        heading = item.get("heading")
        if repair and not heading:
            heading = item.get("title")
            if heading:
                _warning(warnings, "normalized-column-heading", slide_id, index=index)
        heading = str(heading or "").strip()
        if not heading:
            raise ValueError(f"{path}[{index}].heading is required")
        column = {"heading": heading}
        bullets = item.get("bullets")
        text = item.get("text")
        if repair and bullets is None and text is None and "content" in item:
            content = item["content"]
            if isinstance(content, list):
                bullets = content
            else:
                text = content
            _warning(warnings, "normalized-column-content", slide_id, index=index)
        if bullets is not None:
            column["bullets"] = _string_list(bullets, f"{path}[{index}].bullets", repair, warnings, slide_id)
        elif text is not None and str(text).strip():
            column["text"] = str(text).strip()
        else:
            raise ValueError(f"{path}[{index}] requires text or bullets")
        result.append(column)
    return result


def _equations(value, path: str, repair: bool, warnings: list[dict], slide_id: str) -> list[dict]:
    if repair and isinstance(value, str):
        value = [value]
        _warning(warnings, "normalized-list-field", slide_id, field="equations")
    if not isinstance(value, list):
        raise ValueError(f"{path} must be a list")
    result: list[dict] = []
    for index, item in enumerate(value):
        if repair and isinstance(item, str):
            item = {"latex": item}
            _warning(warnings, "normalized-equation-item", slide_id, index=index)
        if not isinstance(item, dict) or not str(item.get("latex", "")).strip():
            raise ValueError(f"{path}[{index}] requires a non-empty latex string")
        result.append({"latex": str(item["latex"]).strip()})
    return result


def _chart(value, path: str, repair: bool, warnings: list[dict], slide_id: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{path} must be an object")
    chart_type = value.get("type", "column")
    if repair and chart_type == "bar":
        chart_type = "column"
        _warning(warnings, "normalized-chart-type", slide_id, requested="bar", actual="column")
    categories = value.get("categories")
    series = value.get("series")
    if repair and categories is None:
        categories = value.get("labels")
        if categories is not None:
            _warning(warnings, "normalized-chart-categories", slide_id)
    if repair and series is None and isinstance(value.get("datasets"), list):
        series = [
            {"name": item.get("name", item.get("label", "")), "values": item.get("values", item.get("data"))}
            if isinstance(item, dict) else item
            for item in value["datasets"]
        ]
        _warning(warnings, "normalized-chart-series", slide_id)
    if chart_type not in {"column", "line"}:
        raise ValueError(f"{path}.type must be column or line")
    if not isinstance(categories, list) or not categories:
        raise ValueError(f"{path}.categories must be a non-empty list")
    if not all(isinstance(item, (str, int, float)) for item in categories):
        raise ValueError(f"{path}.categories entries must be strings or numbers")
    if not isinstance(series, list) or not series:
        raise ValueError(f"{path}.series must be a non-empty list")
    normalized_series: list[dict] = []
    for index, item in enumerate(series):
        if not isinstance(item, dict):
            raise ValueError(f"{path}.series[{index}] must be an object")
        name = str(item.get("name", "")).strip()
        values = item.get("values")
        if not name or not isinstance(values, list) or not values:
            raise ValueError(f"{path}.series[{index}] requires name and non-empty values")
        if len(values) != len(categories) or not all(isinstance(number, (int, float)) for number in values):
            raise ValueError(f"{path}.series[{index}].values must be numeric and match categories length")
        normalized_series.append({"name": name, "values": values})
    return {"type": chart_type, "categories": categories, "series": normalized_series}


def _canonicalize(
    candidate: dict,
    fallback_title: str = "",
    fallback_audience: str = "",
    repair: bool = False,
) -> tuple[dict, list[dict]]:
    if not isinstance(candidate, dict):
        raise ValueError("Presentation IR must be a JSON object")
    metadata = candidate.get("presentation")
    if not isinstance(metadata, dict):
        raise ValueError("presentation must be an object")
    title = str(metadata.get("title") or fallback_title).strip()
    audience = str(metadata.get("audience") or fallback_audience).strip()
    raw_slides = candidate.get("slides")
    warnings: list[dict] = []
    if not title or not audience or not isinstance(raw_slides, list) or not raw_slides:
        raise ValueError("presentation.title, presentation.audience, and a non-empty slides list are required")
    if metadata.get("slide_count") is not None and int(metadata["slide_count"]) != len(raw_slides):
        if not repair:
            raise ValueError("presentation.slide_count must match slides.length")
        warnings.append({
            "severity": "warning",
            "code": "normalized-slide-count",
            "requested": int(metadata["slide_count"]),
            "actual": len(raw_slides),
        })

    source_catalog = candidate.get("sources", {})
    if not isinstance(source_catalog, dict):
        raise ValueError("sources must be an object keyed by source id")
    for source_id, source in source_catalog.items():
        if not isinstance(source_id, str) or not source_id.strip() or not isinstance(source, dict):
            raise ValueError("sources must contain non-empty string ids mapped to objects")
        if not str(source.get("title", "")).strip():
            raise ValueError(f"sources.{source_id}.title is required")
    slides: list[dict] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_slides):
        if not isinstance(raw, dict):
            raise ValueError(f"slides[{index}] must be an object")
        slide_id = str(raw.get("id", "")).strip()
        slide_type = str(raw.get("type", "")).strip()
        slide_title = str(raw.get("title", "")).strip()
        if not slide_id or slide_id in seen_ids or not re.fullmatch(r"[A-Za-z0-9_-]+", slide_id):
            raise ValueError(f"slides[{index}].id must be present and unique")
        if slide_type not in SUPPORTED_SLIDE_TYPES or not slide_title:
            raise ValueError(f"slides[{index}] has an unsupported type or missing title")
        seen_ids.add(slide_id)
        slide = {"id": slide_id, "type": slide_type, "title": slide_title}
        path = f"slides[{index}]"
        content = _content_items(raw.get("content", []), f"{path}.content", repair, warnings, slide_id)
        bullets = _string_list(raw.get("bullets", []), f"{path}.bullets", repair, warnings, slide_id)
        columns = _columns(raw.get("columns", []), f"{path}.columns", repair, warnings, slide_id)
        equations = _equations(raw.get("equations", []), f"{path}.equations", repair, warnings, slide_id)
        steps = _string_list(raw.get("steps", []), f"{path}.steps", repair, warnings, slide_id)
        slide_sources = _string_list(raw.get("sources", []), f"{path}.sources", repair, warnings, slide_id)
        for field, value in (("content", content), ("bullets", bullets), ("columns", columns),
                             ("equations", equations), ("steps", steps), ("sources", slide_sources)):
            if value:
                slide[field] = value
        for field in ("subtitle", "problem", "answer", "prompt", "notes"):
            value = raw.get(field)
            if value not in (None, "", []):
                slide[field] = str(value).strip()
        if raw.get("chart") is not None:
            slide["chart"] = _chart(raw["chart"], f"{path}.chart", repair, warnings, slide_id)
        missing_sources = [source_id for source_id in slide.get("sources", []) if source_id not in source_catalog]
        if missing_sources:
            raise ValueError(f"{slide_id} references missing sources: {', '.join(missing_sources)}")
        if slide_type == "concept" and not any(slide.get(field) for field in ("subtitle", "content", "bullets")):
            raise ValueError(f"{slide_id} concept requires subtitle, content, or bullets")
        if slide_type == "bullets" and not slide.get("bullets"):
            raise ValueError(f"{slide_id} bullets slide requires bullets")
        if slide_type in {"two_column", "comparison"} and len(slide.get("columns", [])) != 2:
            raise ValueError(f"{slide_id} {slide_type} requires exactly two populated columns")
        if slide_type == "equation_explanation" and not slide.get("equations"):
            raise ValueError(f"{slide_id} requires at least one equation")
        if slide_type == "chart":
            if not isinstance(slide.get("chart"), dict):
                raise ValueError(f"{slide_id} requires valid chart data")
            provenance = slide.get("notes", "").lower()
            if not slide.get("sources") and not any(word in provenance for word in ("illustrative", "synthetic")):
                raise ValueError(f"{slide_id} chart requires a source or notes labeling the data illustrative/synthetic")
        if slide_type == "process" and len(slide.get("steps", [])) < 2:
            raise ValueError(f"{slide_id} requires at least two process steps")
        if slide_type == "worked_example" and (not slide.get("problem") or not slide.get("steps") or not slide.get("answer")):
            raise ValueError(f"{slide_id} worked_example requires problem, steps, and answer")
        if slide_type == "exercise" and not slide.get("prompt"):
            raise ValueError(f"{slide_id} exercise requires a prompt")
        if slide_type == "summary" and not (slide.get("bullets") or slide.get("content")):
            raise ValueError(f"{slide_id} summary requires bullets or content")
        if len(slide_title) > 72:
            warnings.append({"severity": "warning", "code": "long-title", "slide_id": slide_id})
        if len(slide.get("bullets", [])) > 6:
            warnings.append({"severity": "warning", "code": "dense-bullets", "slide_id": slide_id})
        slides.append(slide)

    if slides[0]["type"] != "title":
        raise ValueError("the first slide must be a title slide")
    if slides[-1]["type"] not in {"summary", "exercise"}:
        raise ValueError("the final slide must be a summary or exercise")

    raw_theme = candidate.get("theme") or {}
    if not isinstance(raw_theme, dict):
        if not repair:
            raise ValueError("theme must be an object")
        warnings.append({"severity": "warning", "code": "defaulted-theme"})
        raw_theme = {}
    theme = {name: raw_theme.get(name, default) for name, default in THEME_DEFAULTS.items()}
    if theme["aspect_ratio"] not in {"16:9", "4:3"}:
        raise ValueError("theme.aspect_ratio must be 16:9 or 4:3")
    for color in ("background", "surface", "primary", "accent", "secondary", "text", "muted"):
        value = str(theme[color]).strip().lstrip("#").upper()
        if len(value) != 6 or any(char not in "0123456789ABCDEF" for char in value):
            raise ValueError(f"theme.{color} must be a six-digit hex color")
        theme[color] = f"#{value}"

    canonical = {
        "presentation": {
            "title": title, "audience": audience, "slide_count": len(slides),
            "language": str(metadata.get("language", "English")),
        },
        "theme": theme,
        "slides": slides,
        "sources": source_catalog,
    }
    return canonical, warnings


def lambda_handler(event, context):
    import boto3

    s3 = boto3.client("s3")
    dynamodb = boto3.resource("dynamodb")
    bucket = os.environ["S3_BUCKET"]
    table = dynamodb.Table(os.environ["PROJECTS_TABLE"])
    user_id = event["user_id"]
    project_id = event["project_id"]
    job_id = event["job_id"]
    version = event["version"]
    candidate = json.loads(s3.get_object(Bucket=bucket, Key=event["candidate_key"])["Body"].read())
    project = table.get_item(
        Key={"pk": f"USER#{user_id}", "sk": f"PROJECT#{project_id}"},
        ConsistentRead=True,
    ).get("Item", {})
    canonical, warnings = _canonicalize(
        candidate,
        fallback_title=str(project.get("topic", "")),
        fallback_audience=str(project.get("audience", "")),
        repair=True,
    )
    expected_slide_count = int(project.get("slide_count", len(canonical["slides"])))
    if len(canonical["slides"]) != expected_slide_count:
        raise ValueError(
            f"validated slide count {len(canonical['slides'])} does not match requested count {expected_slide_count}"
        )

    prefix = f"users/{user_id}/projects/{project_id}"
    ir_key = f"{prefix}/ir/deck-{version}.json"
    s3.put_object(
        Bucket=bucket,
        Key=ir_key,
        Body=json.dumps(canonical, ensure_ascii=False).encode("utf-8"),
        ContentType="application/json",
    )
    now = int(time.time())
    table.put_item(Item={
        "pk": f"USER#{user_id}",
        "sk": f"PROJECT#{project_id}#VERSION#{version}",
        "entity_type": "VERSION",
        "project_id": project_id,
        "version": version,
        "status": "VALIDATED",
        "ir_key": ir_key,
        "warnings": warnings,
        "created_at": now,
    })
    table.update_item(
        Key={"pk": f"USER#{user_id}", "sk": f"PROJECT#{project_id}"},
        UpdateExpression="SET #s=:status, progress=:progress, current_version=:version, ir_key=:ir, updated_at=:now",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={
            ":status": "VALIDATED", ":progress": 60, ":version": version, ":ir": ir_key, ":now": now,
        },
    )
    table.update_item(
        Key={"pk": f"USER#{user_id}", "sk": f"PROJECT#{project_id}#JOB#{job_id}"},
        UpdateExpression="SET #s=:status",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":status": "VALIDATED"},
    )
    return {**event, "ir_key": ir_key, "slide_count": len(canonical["slides"])}
