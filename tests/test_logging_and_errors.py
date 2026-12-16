"""Tests for structured stderr logging, privacy redaction, error catalog coverage,
single version source of truth, and new Phase 1 MCP tools/resources.
"""

from __future__ import annotations

import contextlib
import io
import json
import logging
import re
import tempfile
import tomllib
import unittest
from pathlib import Path

from compiler import __version__ as PACKAGE_VERSION
from compiler.app.errors import ALL_ERROR_CODES
from compiler.app.limits import SCHEMA_VERSION
from compiler.app.mcp_service import PresentationService

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "gradient_descent.json"
ERRORS_DOC = ROOT / "docs" / "ERRORS.md"
PYPROJECT = ROOT / "pyproject.toml"


def _load_example() -> dict:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


class VersionAndErrorCatalogTests(unittest.TestCase):
    def test_single_version_source_of_truth(self):
        self.assertRegex(PACKAGE_VERSION, r"^\d+\.\d+\.\d+")
        pyproject_data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
        project_cfg = pyproject_data["project"]
        # pyproject.toml must read version dynamically from compiler/__init__.py
        self.assertIn("version", project_cfg.get("dynamic", []))
        self.assertNotIn("version", project_cfg)
        dynamic_version = (
            pyproject_data.get("tool", {})
            .get("setuptools", {})
            .get("dynamic", {})
            .get("version", {})
        )
        self.assertEqual("compiler.__version__", dynamic_version.get("attr"))

    def test_every_error_code_is_documented_in_errors_md(self):
        self.assertTrue(ERRORS_DOC.is_file(), f"Missing {ERRORS_DOC}")
        doc_text = ERRORS_DOC.read_text(encoding="utf-8")
        missing = sorted(code for code in ALL_ERROR_CODES if f"`{code}`" not in doc_text)
        self.assertEqual(
            [],
            missing,
            f"Error/warning codes missing from docs/ERRORS.md: {missing}",
        )


class LoggingAndMCPToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_logs_only_to_stderr_and_never_leak_sensitive_data(self):
        from mcp import Client
        from compiler.app.mcp_server import configure_service, mcp

        secret_ir_text = "CONFIDENTIAL_IR_SENTINEL_99481"
        secret_token = "eyJhbGciOiJSUzI1NiJ9.SECRET_TOKEN_PAYLOAD.SIGNATURE"
        secret_user = "alice.secret.educator@university.edu"

        deck = _load_example()
        deck["presentation"]["title"] = secret_ir_text
        deck["slides"][0]["title"] = secret_ir_text
        deck["slides"][1]["notes"] = f"Prepared by {secret_user} with {secret_token}"

        stdout_buf = io.StringIO()
        stderr_buf = io.StringIO()

        # Rebind any stderr StreamHandlers on the lectureforge logger so we capture output cleanly
        lf_logger = logging.getLogger("lectureforge")
        capture_handler = logging.StreamHandler(stderr_buf)
        if lf_logger.handlers and lf_logger.handlers[0].formatter:
            capture_handler.setFormatter(lf_logger.handlers[0].formatter)
        lf_logger.addHandler(capture_handler)
        try:
            with tempfile.TemporaryDirectory(prefix="lf-log-test-") as tmp:
                configure_service(tmp)
                with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
                    async with Client(mcp) as client:
                        val = await client.call_tool("validate_presentation", {"presentation": deck})
                        self.assertFalse(val.is_error)
                        self.assertIn("request_id", val.structured_content)

                        ren = await client.call_tool("render_presentation", {"presentation": deck})
                        self.assertFalse(ren.is_error)
                        self.assertIn("request_id", ren.structured_content)

                        # Trigger an error path as well
                        bad = await client.call_tool(
                            "get_project",
                            {"project_id": "proj_" + "0" * 24},
                        )
                        # Error response must include request_id in text or structured content
                        err_text = "".join(
                            getattr(block, "text", "") for block in bad.content
                        )
                        self.assertTrue(
                            "request_id" in err_text
                            or (
                                isinstance(bad.structured_content, dict)
                                and "request_id" in bad.structured_content
                            ),
                            f"Expected request_id on error response: {bad}",
                        )
        finally:
            lf_logger.removeHandler(capture_handler)

        # Protocol safety: ZERO bytes on stdout
        self.assertEqual(
            "",
            stdout_buf.getvalue(),
            f"Unexpected output leaked to stdout: {stdout_buf.getvalue()!r}",
        )

        # Structured JSON lines on stderr, with zero sensitive leakage
        raw_lines = [line.strip() for line in stderr_buf.getvalue().splitlines() if line.strip()]
        json_lines = []
        for line in raw_lines:
            if line.startswith("{"):
                parsed = json.loads(line)
                json_lines.append(parsed)
                self.assertIn("request_id", parsed)
        self.assertTrue(json_lines, "Expected at least one structured JSON log line on stderr")

        full_stderr = stderr_buf.getvalue()
        self.assertNotIn(secret_ir_text, full_stderr)
        self.assertNotIn(secret_token, full_stderr)
        self.assertNotIn(secret_user, full_stderr)

    async def test_server_info_limits_and_delete_tools(self):
        from mcp import Client
        from compiler.app.mcp_server import configure_service, mcp

        with tempfile.TemporaryDirectory(prefix="lf-tools-test-") as tmp:
            configure_service(tmp)
            async with Client(mcp) as client:
                # 1. get_server_info tool
                info_res = await client.call_tool("get_server_info", {})
                self.assertFalse(info_res.is_error)
                info = info_res.structured_content
                self.assertEqual(PACKAGE_VERSION, info["version"])
                self.assertEqual(SCHEMA_VERSION, info["schema_version"])
                self.assertIn("limits", info)
                self.assertIn("request_id", info)

                # 2. lectureforge://limits resource
                resources = await client.list_resources()
                uris = {str(r.uri) for r in resources.resources}
                self.assertIn("lectureforge://limits", uris)

                limits_res = await client.read_resource("lectureforge://limits")
                limits_data = json.loads(limits_res.contents[0].text)
                self.assertEqual(100, limits_data["deck"]["max_slides"])
                self.assertEqual(SCHEMA_VERSION, limits_data["schema_version"])

                # 3. Render v1 and v2, then delete_version and delete_project
                deck = _load_example()
                r1 = await client.call_tool("render_presentation", {"presentation": deck})
                self.assertFalse(r1.is_error)
                project_id = r1.structured_content["project_id"]

                deck_v2 = _load_example()
                deck_v2["presentation"]["title"] = "Revised Title"
                deck_v2["slides"][0]["title"] = "Revised Title"
                r2 = await client.call_tool(
                    "render_presentation",
                    {
                        "presentation": deck_v2,
                        "project_id": project_id,
                        "expected_base_version": "v1",
                    },
                )
                self.assertFalse(r2.is_error)
                self.assertEqual("v2", r2.structured_content["version"])

                # Delete v1
                del_v1 = await client.call_tool(
                    "delete_version",
                    {"project_id": project_id, "version": "v1"},
                )
                self.assertFalse(del_v1.is_error)
                self.assertIn("request_id", del_v1.structured_content)

                versions = await client.call_tool("list_versions", {"project_id": project_id})
                version_names = [v["version"] for v in versions.structured_content["versions"]]
                self.assertEqual(["v2"], version_names)

                # Delete entire project and verify no files remain on disk
                del_proj = await client.call_tool("delete_project", {"project_id": project_id})
                self.assertFalse(del_proj.is_error)
                self.assertIn("request_id", del_proj.structured_content)

                project_dir = Path(tmp) / "projects" / project_id
                self.assertFalse(project_dir.exists(), "Project directory must be completely removed")

                listed = await client.call_tool("list_projects", {})
                project_ids = [p["project_id"] for p in listed.structured_content["projects"]]
                self.assertNotIn(project_id, project_ids)


if __name__ == "__main__":
    unittest.main()
