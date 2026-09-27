from __future__ import annotations

import json
import os
import re
import time
import uuid
from decimal import Decimal

import boto3
from botocore.config import Config


dynamodb = boto3.resource("dynamodb")
s3_region = os.environ.get("AWS_REGION", "ap-south-1")
s3 = boto3.client(
    "s3",
    region_name=s3_region,
    endpoint_url=f"https://s3.{s3_region}.amazonaws.com",
    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
)
sfn = boto3.client("stepfunctions")
table = dynamodb.Table(os.environ["PROJECTS_TABLE"])
bucket = os.environ["S3_BUCKET"]
state_machine_arn = os.environ["STATE_MACHINE_ARN"]
PROJECT_RE = re.compile(r"^proj_[a-f0-9]{24}$")


class Encoder(json.JSONEncoder):
    def default(self, value):
        if isinstance(value, Decimal):
            return int(value) if value % 1 == 0 else float(value)
        return super().default(value)


def _response(status: int, body: dict | list) -> dict:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(body, cls=Encoder),
    }


def _payload(event: dict) -> dict:
    if not event.get("body"):
        return {}
    value = json.loads(event["body"])
    if not isinstance(value, dict):
        raise ValueError("Body must be a JSON object")
    return value


def _user_id(event: dict, payload: dict) -> str:
    claims = event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})
    return str(claims.get("sub") or payload.get("user_id") or "local-development")


def _project_key(user_id: str, project_id: str) -> dict:
    return {"pk": f"USER#{user_id}", "sk": f"PROJECT#{project_id}"}


def _load_project(user_id: str, project_id: str) -> dict | None:
    return table.get_item(Key=_project_key(user_id, project_id), ConsistentRead=True).get("Item")


def _create(event: dict) -> dict:
    data = _payload(event)
    user_id = _user_id(event, data)
    topic = str(data.get("topic", "")).strip()
    audience = str(data.get("audience", "")).strip()
    slide_count = int(data.get("slide_count", 10))
    if not topic or not audience or not 6 <= slide_count <= 30:
        raise ValueError("topic, audience, and slide_count between 6 and 30 are required")

    now = int(time.time())
    project_id = "proj_" + uuid.uuid4().hex[:24]
    prefix = f"users/{user_id}/projects/{project_id}"
    item = {
        **_project_key(user_id, project_id),
        "entity_type": "PROJECT",
        "project_id": project_id,
        "user_id": user_id,
        "topic": topic,
        "audience": audience,
        "slide_count": slide_count,
        "instructions": str(data.get("instructions", "")),
        "status": "DRAFT",
        "progress": 0,
        "version_number": 0,
        "created_at": now,
        "updated_at": now,
    }
    table.put_item(Item=item, ConditionExpression="attribute_not_exists(pk)")
    s3.put_object(
        Bucket=bucket,
        Key=f"{prefix}/input/request.json",
        Body=json.dumps(data).encode("utf-8"),
        ContentType="application/json",
    )
    template_key = f"{prefix}/input/template.pptx"
    upload_url = s3.generate_presigned_url(
        "put_object",
        Params={
            "Bucket": bucket,
            "Key": template_key,
            "ContentType": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        },
        ExpiresIn=900,
    )
    return _response(201, {
        "project_id": project_id,
        "status": "DRAFT",
        "template_upload": {"url": upload_url, "key": template_key, "expires_in": 900},
    })


def _start_job(event: dict, project_id: str, mode: str) -> dict:
    data = _payload(event)
    user_id = _user_id(event, data)
    project = _load_project(user_id, project_id)
    if not project:
        return _response(404, {"error": "Project not found"})
    revision_instructions = str(data.get("instructions", "")).strip()
    if mode == "revise" and not revision_instructions:
        raise ValueError("revision instructions are required")
    if mode == "revise" and not project.get("current_version"):
        raise ValueError("the first deck version must complete before revision")

    previous_version_number = int(project.get("version_number", 0))
    version_number = previous_version_number + 1
    version = f"v{version_number}"
    job_id = "job_" + uuid.uuid4().hex[:20]
    now = int(time.time())
    key = _project_key(user_id, project_id)
    table.update_item(
        Key=key,
        ConditionExpression="version_number = :previous",
        UpdateExpression="SET #s=:queued, progress=:progress, version_number=:next, current_job_id=:job, updated_at=:now",
        ExpressionAttributeNames={"#s": "status"},
        ExpressionAttributeValues={
            ":previous": previous_version_number,
            ":next": version_number,
            ":queued": "QUEUED",
            ":progress": 5,
            ":job": job_id,
            ":now": now,
        },
    )
    job_key = {"pk": f"USER#{user_id}", "sk": f"PROJECT#{project_id}#JOB#{job_id}"}
    table.put_item(Item={
        **job_key,
        "entity_type": "JOB",
        "project_id": project_id,
        "job_id": job_id,
        "mode": mode,
        "version": version,
        "status": "QUEUED",
        "created_at": now,
    })
    execution_input = {
        "user_id": user_id,
        "project_id": project_id,
        "job_id": job_id,
        "mode": mode,
        "version": version,
        "version_number": version_number,
        "revision_instructions": revision_instructions,
    }
    try:
        execution = sfn.start_execution(
            stateMachineArn=state_machine_arn,
            name=f"{project_id}-{version}-{uuid.uuid4().hex[:8]}",
            input=json.dumps(execution_input),
        )
    except Exception:
        table.update_item(
            Key=key,
            UpdateExpression="SET #s=:failed, error_message=:error",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":failed": "FAILED", ":error": "Unable to start generation workflow"},
        )
        table.update_item(
            Key=job_key,
            UpdateExpression="SET #s=:failed",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":failed": "FAILED"},
        )
        raise
    table.update_item(
        Key=job_key,
        UpdateExpression="SET execution_arn=:execution",
        ExpressionAttributeValues={":execution": execution["executionArn"]},
    )
    return _response(202, {"project_id": project_id, "job_id": job_id, "version": version, "status": "QUEUED"})


def _get(event: dict, project_id: str) -> dict:
    user_id = _user_id(event, {})
    item = _load_project(user_id, project_id)
    if not item:
        return _response(404, {"error": "Project not found"})
    if item.get("status") == "COMPLETED" and item.get("output_prefix"):
        prefix = item["output_prefix"]
        item["downloads"] = {
            name: s3.generate_presigned_url(
                "get_object", Params={"Bucket": bucket, "Key": prefix + filename}, ExpiresIn=900
            )
            for name, filename in {
                "powerpoint": "lecture.pptx",
                "source_bundle": "source_bundle.zip",
                "presentation_ir": "lecture.json",
            }.items()
        }
    return _response(200, item)


def _versions(event: dict, project_id: str) -> dict:
    user_id = _user_id(event, {})
    if not _load_project(user_id, project_id):
        return _response(404, {"error": "Project not found"})
    result = table.query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
        ExpressionAttributeValues={
            ":pk": f"USER#{user_id}",
            ":prefix": f"PROJECT#{project_id}#VERSION#",
        },
        ScanIndexForward=False,
    )
    return _response(200, {"project_id": project_id, "versions": result.get("Items", [])})


def lambda_handler(event, context):
    try:
        method = event.get("requestContext", {}).get("http", {}).get("method", "")
        path = event.get("rawPath", "")
        if method == "POST" and path == "/projects":
            return _create(event)
        match = re.fullmatch(r"/projects/(proj_[a-f0-9]{24})(?:/(generate|revisions|versions))?", path)
        if match and PROJECT_RE.fullmatch(match.group(1)):
            project_id, action = match.group(1), match.group(2)
            if method == "GET" and action is None:
                return _get(event, project_id)
            if method == "GET" and action == "versions":
                return _versions(event, project_id)
            if method == "POST" and action == "generate":
                return _start_job(event, project_id, "generate")
            if method == "POST" and action == "revisions":
                return _start_job(event, project_id, "revise")
        return _response(404, {"error": "Not found"})
    except (ValueError, json.JSONDecodeError) as exc:
        return _response(400, {"error": str(exc)})
