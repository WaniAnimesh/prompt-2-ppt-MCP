from __future__ import annotations

import json
import os
import tempfile
import traceback
from pathlib import Path

from .export import compile_file


def main() -> int:
    import boto3

    bucket = os.environ["S3_BUCKET"]
    table_name = os.environ["PROJECTS_TABLE"]
    user_id = os.environ["USER_ID"]
    project_id = os.environ["PROJECT_ID"]
    job_id = os.environ["JOB_ID"]
    version = os.environ.get("DECK_VERSION", "v1")
    prefix = f"users/{user_id}/projects/{project_id}"
    s3 = boto3.client("s3")
    table = boto3.resource("dynamodb").Table(table_name)
    key = {"pk": f"USER#{user_id}", "sk": f"PROJECT#{project_id}"}
    job_key = {"pk": f"USER#{user_id}", "sk": f"PROJECT#{project_id}#JOB#{job_id}"}
    version_key = {"pk": f"USER#{user_id}", "sk": f"PROJECT#{project_id}#VERSION#{version}"}

    try:
        table.update_item(Key=key, UpdateExpression="SET #s=:s, progress=:p",
                          ExpressionAttributeNames={"#s": "status"},
                          ExpressionAttributeValues={":s": "RENDERING", ":p": 70})
        table.update_item(Key=job_key, UpdateExpression="SET #s=:s",
                          ExpressionAttributeNames={"#s": "status"},
                          ExpressionAttributeValues={":s": "RENDERING"})
        table.update_item(Key=version_key, UpdateExpression="SET #s=:s",
                          ExpressionAttributeNames={"#s": "status"},
                          ExpressionAttributeValues={":s": "RENDERING"})
        with tempfile.TemporaryDirectory(prefix="lectureforge-") as directory:
            work = Path(directory)
            deck_json = work / "deck.json"
            s3.download_file(bucket, f"{prefix}/ir/deck-{version}.json", str(deck_json))
            output = work / "output"
            manifest = compile_file(deck_json, output)
            output_prefix = f"{prefix}/versions/{version}/output/"
            for path in output.rglob("*"):
                if path.is_file():
                    s3.upload_file(str(path), bucket, f"{output_prefix}{path.relative_to(output).as_posix()}")
            table.update_item(
                Key=key,
                UpdateExpression="SET #s=:s, progress=:p, output_prefix=:o, manifest=:m, current_version=:v REMOVE error_message",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":s": "COMPLETED", ":p": 100, ":o": output_prefix,
                    ":m": json.dumps(manifest, separators=(",", ":")), ":v": version,
                },
            )
            for record_key in (job_key, version_key):
                table.update_item(
                    Key=record_key,
                    UpdateExpression="SET #s=:s, output_prefix=:o",
                    ExpressionAttributeNames={"#s": "status"},
                    ExpressionAttributeValues={":s": "COMPLETED", ":o": output_prefix},
                )
        return 0
    except Exception as exc:
        traceback.print_exc()
        table.update_item(
            Key=key,
            UpdateExpression="SET #s=:s, error_message=:e",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":s": "FAILED", ":e": str(exc)[:1000]},
        )
        for record_key in (job_key, version_key):
            table.update_item(
                Key=record_key,
                UpdateExpression="SET #s=:s, error_message=:e",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={":s": "FAILED", ":e": str(exc)[:1000]},
            )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
