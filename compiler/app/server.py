"""Legacy local HTTP API server (S2). Use the MCP server (compiler.app.mcp_server) for current workflows."""
from __future__ import annotations

import json
import mimetypes
import re
import threading
import traceback
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from .. import __version__
from .export import compile_project
from .models import PresentationSpec
from .planner import plan_lecture


ROOT = Path(__file__).resolve().parents[2]
PROJECTS = ROOT / "local-data" / "projects"
MAX_JSON_BODY = 5 * 1024 * 1024
MAX_TEMPLATE_BODY = 50 * 1024 * 1024
ALLOWED_ORIGINS = {"http://localhost:3000", "http://127.0.0.1:3000"}


def _record_path(project_id: str) -> Path:
    return PROJECTS / project_id / "project.json"


def _read_record(project_id: str) -> dict:
    path = _record_path(project_id)
    if not path.is_file():
        raise FileNotFoundError(project_id)
    return json.loads(path.read_text(encoding="utf-8"))


def _write_record(project_id: str, record: dict) -> None:
    path = _record_path(project_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, indent=2), encoding="utf-8")
    temporary.replace(path)


def _run_job(project_id: str, version: str, mode: str, revision: str) -> None:
    try:
        record = _read_record(project_id)
        record.update(status="PLANNING", progress=25)
        _write_record(project_id, record)
        if mode == "revise":
            previous = f"v{int(version[1:]) - 1}"
            prior_path = PROJECTS / project_id / "versions" / previous / "output" / "lecture.json"
            spec = PresentationSpec.load(prior_path)
            spec.slides[-1].notes = (spec.slides[-1].notes + "\n" + f"Local revision request: {revision}").strip()
        else:
            spec = plan_lecture(record["topic"], record["audience"], int(record["slide_count"]), record["instructions"])
        record.update(status="VALIDATED", progress=60, current_version=version)
        _write_record(project_id, record)
        output = PROJECTS / project_id / "versions" / version / "output"
        manifest = compile_project(spec, output)
        record.update(
            status="COMPLETED", progress=100, current_version=version,
            output_prefix=f"versions/{version}/output/", manifest=manifest,
        )
        record.pop("error_message", None)
        _write_record(project_id, record)
    except Exception as exc:
        traceback.print_exc()
        try:
            record = _read_record(project_id)
            record.update(status="FAILED", error_message=str(exc)[:1000])
            _write_record(project_id, record)
        except Exception:
            traceback.print_exc()


class AppHandler(BaseHTTPRequestHandler):
    server_version = f"LectureForge/{__version__}"

    def _cors(self) -> None:
        origin = self.headers.get("Origin")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "content-type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: dict | list) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_JSON_BODY:
            raise ValueError("Request body must be JSON and no larger than 5 MB")
        value = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("Request body must be a JSON object")
        return value

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Content-Length", "0")
        self._cors()
        self.end_headers()

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in {"/", "/api/health"}:
            self._json(HTTPStatus.OK, {"status": "ok", "service": "lectureforge", "mode": "local-api"})
            return
        if path == "/api/example":
            self._send(HTTPStatus.OK, (ROOT / "examples" / "gradient_descent.json").read_bytes(), "application/json; charset=utf-8")
            return
        match = re.fullmatch(r"/projects/(proj_[a-f0-9]{24})(?:/(versions))?", path)
        if match:
            self._get_project(match.group(1), versions=bool(match.group(2)))
            return
        if path.startswith("/api/download/"):
            self._download(path)
            return
        self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        try:
            payload = self._body()
            if path == "/projects":
                self._create_project(payload)
                return
            match = re.fullmatch(r"/projects/(proj_[a-f0-9]{24})/(generate|revisions)", path)
            if match:
                self._start_job(match.group(1), match.group(2), payload)
                return
            if path == "/api/plan":
                spec = plan_lecture(str(payload.get("topic", "")), str(payload.get("audience", "")),
                                    int(payload.get("slide_count", 10)), str(payload.get("instructions", "")))
                self._json(HTTPStatus.OK, spec.to_dict())
                return
            if path == "/api/compile":
                spec = PresentationSpec.from_dict(payload.get("deck", payload))
                project_id = uuid.uuid4().hex[:12]
                output = PROJECTS / project_id
                manifest = compile_project(spec, output)
                self._json(HTTPStatus.CREATED, {"project_id": project_id, "manifest": manifest})
                return
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
        except FileNotFoundError:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Project not found"})
        except (ValueError, json.JSONDecodeError) as exc:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except Exception:
            traceback.print_exc()
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Request failed; see the local API log."})

    def do_PUT(self) -> None:
        path = urlparse(self.path).path
        match = re.fullmatch(r"/api/local-upload/(proj_[a-f0-9]{24})/template\.pptx", path)
        if not match:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > MAX_TEMPLATE_BODY:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "Template must be between 1 byte and 50 MB"})
            return
        target = PROJECTS / match.group(1) / "input" / "template.pptx"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.rfile.read(length))
        self._send(HTTPStatus.OK, b"", "application/octet-stream")

    def _create_project(self, data: dict) -> None:
        topic = str(data.get("topic", "")).strip()
        audience = str(data.get("audience", "")).strip()
        slide_count = int(data.get("slide_count", 10))
        if not topic or not audience or not 6 <= slide_count <= 30:
            raise ValueError("topic, audience, and slide_count between 6 and 30 are required")
        project_id = "proj_" + uuid.uuid4().hex[:24]
        record = {
            "project_id": project_id, "topic": topic, "audience": audience,
            "slide_count": slide_count, "instructions": str(data.get("instructions", "")),
            "status": "DRAFT", "progress": 0, "version_number": 0,
        }
        _write_record(project_id, record)
        host = self.headers.get("Host", "127.0.0.1:8080")
        self._json(HTTPStatus.CREATED, {
            **record,
            "template_upload": {
                "url": f"http://{host}/api/local-upload/{project_id}/template.pptx",
                "key": f"local-data/projects/{project_id}/input/template.pptx",
                "expires_in": 900,
            },
        })

    def _start_job(self, project_id: str, action: str, data: dict) -> None:
        record = _read_record(project_id)
        mode = "revise" if action == "revisions" else "generate"
        revision = str(data.get("instructions", "")).strip()
        if mode == "revise" and (not revision or record.get("status") != "COMPLETED"):
            raise ValueError("a completed project and revision instructions are required")
        record["version_number"] = int(record.get("version_number", 0)) + 1
        version = f"v{record['version_number']}"
        record.update(status="QUEUED", progress=5, current_job_id="job_" + uuid.uuid4().hex[:20])
        _write_record(project_id, record)
        threading.Thread(target=_run_job, args=(project_id, version, mode, revision), daemon=True).start()
        self._json(HTTPStatus.ACCEPTED, {
            "project_id": project_id, "job_id": record["current_job_id"],
            "version": version, "status": "QUEUED", "progress": 5,
        })

    def _get_project(self, project_id: str, versions: bool = False) -> None:
        record = _read_record(project_id)
        if versions:
            items = []
            versions_root = PROJECTS / project_id / "versions"
            for directory in sorted(versions_root.glob("v*"), reverse=True) if versions_root.exists() else []:
                manifest_path = directory / "output" / "manifest.json"
                if manifest_path.is_file():
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                    items.append({"version": directory.name, "status": manifest.get("status"), "manifest": manifest})
            self._json(HTTPStatus.OK, {"project_id": project_id, "versions": items})
            return
        if record.get("status") == "COMPLETED":
            version = record["current_version"]
            host = self.headers.get("Host", "127.0.0.1:8080")
            api_base = f"http://{host}"
            record["downloads"] = {
                "powerpoint": f"{api_base}/api/download/{project_id}/{version}/lecture.pptx",
                "source_bundle": f"{api_base}/api/download/{project_id}/{version}/source_bundle.zip",
                "presentation_ir": f"{api_base}/api/download/{project_id}/{version}/lecture.json",
            }
        self._json(HTTPStatus.OK, record)

    def _download(self, request_path: str) -> None:
        parts = [unquote(part) for part in request_path.split("/") if part]
        if len(parts) != 5:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        project_id, version, filename = parts[2], parts[3], parts[4]
        target = (PROJECTS / project_id / "versions" / version / "output" / filename).resolve()
        root = PROJECTS.resolve()
        if not target.is_relative_to(root) or not target.is_file():
            self._json(HTTPStatus.NOT_FOUND, {"error": "File not found"})
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(target.stat().st_size))
        self.send_header("Content-Disposition", f'attachment; filename="{target.name}"')
        self._cors()
        self.end_headers()
        with target.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                self.wfile.write(chunk)

    def log_message(self, format: str, *args) -> None:
        print(f"{self.address_string()} - {format % args}")


def serve(host: str = "127.0.0.1", port: int = 8080) -> None:
    PROJECTS.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((host, port), AppHandler)
    print(f"LectureForge local API is running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
