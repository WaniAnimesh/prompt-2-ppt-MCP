from __future__ import annotations

import json
import os

try:
    from validation_helper.handler import _canonicalize
except ModuleNotFoundError:  # Local package execution; Lambda uses validation_helper directly.
    from backend.validation_helper.handler import _canonicalize


bedrock = None
s3 = None
table = None
bucket = None
model_id = None


def _init_resources() -> None:
    global bedrock, s3, table, bucket, model_id
    if bedrock is not None:
        return
    import boto3

    bedrock = boto3.client("bedrock-runtime")
    s3 = boto3.client("s3")
    table = boto3.resource("dynamodb").Table(os.environ["PROJECTS_TABLE"])
    bucket = os.environ["S3_BUCKET"]
    model_id = os.environ["BEDROCK_MODEL_ID"]


SYSTEM_PROMPT = """You are the content architecture stage of LectureForge. Return only one valid JSON object.
Required top-level keys: presentation, theme, slides, sources.
presentation must be an object with title, audience, slide_count, and language. Copy the requested audience exactly.
theme must be an object with aspect_ratio, background, surface, primary, accent, secondary, text, muted, title_font, and body_font.
Use six-digit hex colors and aspect_ratio 16:9 unless the request says otherwise.
Supported slide types: title, section, concept, bullets, two_column, equation_explanation, comparison, chart, process, worked_example, exercise, summary.
Every slide needs a unique string id, type, and takeaway-style title. presentation.slide_count must exactly match slides.length.
Use these exact nested shapes; do not substitute common charting-library or UI keys:
- content: [{"type":"paragraph","text":"Audience-facing explanation"}]
- bullets, steps, and slide sources: arrays of non-empty strings
- columns: exactly [{"heading":"...","text":"..."}, {"heading":"...","bullets":["..."]}]
- equations: [{"latex":"..."}]
- chart: {"type":"column|line","categories":["..."],"series":[{"name":"...","values":[1,2]}]}
Type-specific requirements:
- concept needs subtitle, content, or bullets; bullets needs at least one bullet.
- two_column and comparison need exactly two populated columns.
- worked_example needs problem, steps, and a verified answer.
- exercise needs a prompt; process needs at least two steps; summary needs bullets or content.
- chart needs valid chart data and either a slide source id or notes that explicitly label the values as illustrative/synthetic. Never present invented values as measured accuracy or benchmark results.
- equation_explanation needs at least one equation.
Use audience-facing copy and a cumulative lecture narrative. Start with a title, include application or practice, and end with a summary.
Do not invent sources. Use an empty sources object unless verified references were supplied.
Use equations only when they improve understanding; each equation is {"latex":"..."}.
Use charts only with explicitly labeled illustrative data or user-supplied data.
Before returning, silently audit that every slide has the fields its renderer consumes, every worked example is well-posed and its answer follows from its steps, quantitative claims have provenance, the requested slide count is exact, and the final slide resolves the lecture.
Never emit PowerPoint coordinates or Python rendering code. The deterministic compiler owns layout."""

MAX_GENERATION_ATTEMPTS = 3


def _response_text(response: dict) -> str:
    value = "".join(part.get("text", "") for part in response["output"]["message"]["content"])
    return value.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()


def _generate_valid_candidate(
    request: dict,
    bedrock_client=None,
    selected_model_id: str | None = None,
) -> tuple[dict, list[dict]]:
    if bedrock_client is None:
        _init_resources()
        bedrock_client = bedrock
        selected_model_id = model_id
    if not selected_model_id:
        raise ValueError("A Bedrock model id is required")
    messages = [{"role": "user", "content": [{"text": json.dumps(request, ensure_ascii=False)}]}]
    last_error = "unknown validation error"
    for attempt in range(1, MAX_GENERATION_ATTEMPTS + 1):
        response = bedrock_client.converse(
            modelId=selected_model_id,
            system=[{"text": SYSTEM_PROMPT}],
            messages=messages,
            inferenceConfig={"maxTokens": 8000, "temperature": 0.2},
        )
        text = _response_text(response)
        try:
            candidate = json.loads(text)
            canonical, warnings = _canonicalize(
                candidate,
                fallback_title=str(request.get("topic", "")),
                fallback_audience=str(request.get("audience", "")),
                repair=True,
            )
            requested_count = int(request.get("slide_count", len(canonical["slides"])))
            if len(canonical["slides"]) != requested_count:
                raise ValueError(
                    f"presentation contains {len(canonical['slides'])} slides; exactly {requested_count} were requested"
                )
            requested_audience = str(request.get("audience", "")).strip()
            if requested_audience and canonical["presentation"]["audience"] != requested_audience:
                raise ValueError("presentation.audience must exactly match the requested audience")
            return canonical, warnings
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            last_error = str(exc)
            if attempt == MAX_GENERATION_ATTEMPTS:
                break
            messages.extend([
                {"role": "assistant", "content": [{"text": text}]},
                {"role": "user", "content": [{"text": (
                    "The response failed LectureForge IR validation: " + last_error +
                    ". Return a complete corrected JSON object. Preserve the requested slide count and use the exact nested shapes in the system instructions."
                )}]},
            ])
    raise ValueError(f"Bedrock could not produce valid presentation IR after {MAX_GENERATION_ATTEMPTS} attempts: {last_error}")


def _set_status(user_id: str, project_id: str, job_id: str, status: str, progress: int) -> None:
    _init_resources()
    table.update_item(
        Key={"pk": f"USER#{user_id}", "sk": f"PROJECT#{project_id}"},
        UpdateExpression="SET #s=:status, progress=:progress",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":status": status, ":progress": progress},
    )
    table.update_item(
        Key={"pk": f"USER#{user_id}", "sk": f"PROJECT#{project_id}#JOB#{job_id}"},
        UpdateExpression="SET #s=:status",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={":status": status},
    )


def lambda_handler(event, context):
    _init_resources()
    user_id = event["user_id"]
    project_id = event["project_id"]
    job_id = event["job_id"]
    version = event["version"]
    mode = event.get("mode", "generate")
    key = {"pk": f"USER#{user_id}", "sk": f"PROJECT#{project_id}"}
    item = table.get_item(Key=key, ConsistentRead=True)["Item"]
    _set_status(user_id, project_id, job_id, "PLANNING", 25)

    request = {
        "mode": mode,
        "topic": item["topic"],
        "audience": item["audience"],
        "slide_count": int(item["slide_count"]),
        "requirements": item.get("instructions", ""),
    }
    if mode == "revise":
        previous_number = int(event["version_number"]) - 1
        previous_key = f"users/{user_id}/projects/{project_id}/ir/deck-v{previous_number}.json"
        previous = json.loads(s3.get_object(Bucket=bucket, Key=previous_key)["Body"].read())
        request.update({
            "revision_instructions": event.get("revision_instructions", ""),
            "current_presentation_ir": previous,
            "revision_rule": "Preserve unaffected slide ids and content. Change only what the revision request requires.",
        })

    candidate, generation_warnings = _generate_valid_candidate(request)

    prefix = f"users/{user_id}/projects/{project_id}"
    candidate_key = f"{prefix}/ir/candidate-{version}.json"
    s3.put_object(
        Bucket=bucket,
        Key=candidate_key,
        Body=json.dumps(candidate, ensure_ascii=False).encode("utf-8"),
        ContentType="application/json",
    )
    _set_status(user_id, project_id, job_id, "VALIDATING", 45)
    return {**event, "candidate_key": candidate_key, "generation_warnings": generation_warnings}
