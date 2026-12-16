from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from compiler.app.mcp_service import ARTIFACT_FILES, PresentationService


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "gradient_descent.json"


class PresentationServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="lectureforge-mcp-test-")
        self.addCleanup(self.temporary.cleanup)
        self.service = PresentationService(self.temporary.name)
        self.deck = json.loads(EXAMPLE.read_text(encoding="utf-8"))

    def test_validate_returns_model_actionable_result(self):
        result = self.service.validate(self.deck, include_canonical=True)
        self.assertTrue(result["valid"])
        self.assertEqual(12, result["slide_count"])
        self.assertEqual(12, len(result["slide_types"]))
        self.assertIn("canonical_ir", result)

        invalid = json.loads(json.dumps(self.deck))
        invalid["slides"][-1].pop("bullets", None)
        result = self.service.validate(invalid)
        self.assertFalse(result["valid"])
        self.assertEqual("missing-field", result["errors"][0]["code"])
        self.assertIn("summary slide requires", result["errors"][0]["message"])

    def test_render_creates_immutable_versions_and_artifacts(self):
        first = self.service.render(self.deck)
        project_id = first["project_id"]
        self.assertEqual("v1", first["version"])
        self.assertEqual(set(ARTIFACT_FILES), set(first["artifacts"]))
        first_powerpoint_hash = first["artifacts"]["powerpoint"]["sha256"]

        revised = json.loads(json.dumps(self.deck))
        revised["presentation"]["title"] = "Gradient Descent, Revised"
        revised["slides"][0]["title"] = "Gradient Descent, Revised"
        second = self.service.render(revised, project_id=project_id, expected_base_version="v1")

        self.assertEqual("v2", second["version"])
        project = self.service.get_project(project_id)
        self.assertEqual("v2", project["current_version"])
        self.assertEqual(["v2", "v1"], [item["version"] for item in project["versions"]])
        self.assertEqual(first_powerpoint_hash, self.service.get_artifact(project_id, "v1", "powerpoint")["sha256"])
        self.assertEqual("Gradient Descent, Revised", self.service.get_presentation_ir(project_id)["presentation"]["title"])

        with self.assertRaisesRegex(ValueError, "Stale revision"):
            self.service.render(revised, project_id=project_id, expected_base_version="v1")

    def test_artifact_identifiers_cannot_escape_data_directory(self):
        with self.assertRaisesRegex(ValueError, "project_id"):
            self.service.get_artifact("../../outside", "v1", "powerpoint")
        with self.assertRaisesRegex(ValueError, "version"):
            self.service.get_artifact("proj_" + "a" * 24, "../v1", "powerpoint")
        with self.assertRaisesRegex(ValueError, "Unknown artifact"):
            self.service.get_artifact("proj_" + "a" * 24, "v1", "../../secret")

    def test_schema_and_example_are_available_as_context(self):
        schema = json.loads(self.service.read_schema())
        example = json.loads(self.service.read_example("gradient_descent"))
        self.assertEqual("LectureForge Presentation IR", schema["title"])
        self.assertEqual("Introduction to Gradient Descent", example["presentation"]["title"])
        with self.assertRaisesRegex(ValueError, "Example name"):
            self.service.read_example("../private")

    def test_remote_artifact_metadata_does_not_disclose_server_paths(self):
        service = PresentationService(self.temporary.name, expose_local_paths=False)
        rendered = service.render(self.deck)
        artifact = rendered["artifacts"]["powerpoint"]
        self.assertNotIn("path", artifact)
        self.assertNotIn("file_uri", artifact)
        self.assertIn("resource_uri", artifact)


class MCPContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_server_advertises_and_executes_the_complete_contract(self):
        from mcp import Client
        from compiler.app.mcp_server import configure_service, mcp

        with tempfile.TemporaryDirectory(prefix="lectureforge-mcp-contract-") as directory:
            configure_service(directory)
            async with Client(mcp) as client:
                tools = await client.list_tools()
                self.assertEqual(
                    {
                        "validate_presentation",
                        "render_presentation",
                        "list_projects",
                        "get_project",
                        "list_versions",
                        "get_presentation_ir",
                        "get_artifact",
                        "delete_version",
                        "delete_project",
                        "get_server_info",
                        "diff_versions",
                        "get_download_link",
                        "revise_slides",
                        "preview_presentation",
                        "get_job_status",
                    },
                    {tool.name for tool in tools.tools},
                )

                resources = await client.list_resources()
                resource_uris = {str(item.uri) for item in resources.resources}
                self.assertIn("lectureforge://schema/presentation", resource_uris)
                self.assertIn("lectureforge://limits", resource_uris)

                templates = await client.list_resource_templates()
                template_uris = {str(item.uri_template) for item in templates.resource_templates}
                self.assertIn("lectureforge://examples/{name}", template_uris)
                self.assertIn(
                    "lectureforge://projects/{project_id}/versions/{version}/artifacts/{artifact}",
                    template_uris,
                )

                prompts = await client.list_prompts()
                self.assertEqual(
                    {"author_presentation", "revise_presentation"},
                    {prompt.name for prompt in prompts.prompts},
                )

                deck = json.loads(EXAMPLE.read_text(encoding="utf-8"))
                validation = await client.call_tool("validate_presentation", {"presentation": deck})
                self.assertFalse(validation.is_error)
                self.assertTrue(validation.structured_content["valid"])

                rendered = await client.call_tool("render_presentation", {"presentation": deck})
                self.assertFalse(rendered.is_error)
                self.assertEqual("v1", rendered.structured_content["version"])
                powerpoint_uri = rendered.structured_content["artifacts"]["powerpoint"]["resource_uri"]
                powerpoint = await client.read_resource(powerpoint_uri)
                self.assertGreater(len(powerpoint.contents[0].blob), 1000)

                schema = await client.read_resource("lectureforge://schema/presentation")
                self.assertIn('"LectureForge Presentation IR"', schema.contents[0].text)

                prompt = await client.get_prompt(
                    "author_presentation",
                    {"topic": "Control systems", "audience": "Engineering students", "slide_count": "8"},
                )
                self.assertIn("validate_presentation", prompt.messages[0].content.text)

    async def test_authenticated_subjects_receive_separate_storage_roots(self):
        from mcp.server.auth.middleware.auth_context import auth_context_var
        from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
        from mcp.server.auth.provider import AccessToken
        from compiler.app.mcp_server import _request_service, configure_service

        with tempfile.TemporaryDirectory(prefix="lectureforge-mcp-tenants-") as directory:
            configure_service(directory)

            def service_for(subject: str):
                access_token = AccessToken(
                    token="not-used",
                    client_id="client-1",
                    scopes=["lectureforge:use"],
                    subject=subject,
                    claims={"iss": "https://issuer.example.com"},
                )
                context = auth_context_var.set(AuthenticatedUser(access_token))
                try:
                    return _request_service()
                finally:
                    auth_context_var.reset(context)

            alice = service_for("alice")
            alice_again = service_for("alice")
            bob = service_for("bob")
            self.assertEqual(alice.data_dir, alice_again.data_dir)
            self.assertNotEqual(alice.data_dir, bob.data_dir)
            self.assertFalse(alice.expose_local_paths)
            self.assertTrue(alice.data_dir.is_relative_to(Path(directory).resolve()))


if __name__ == "__main__":
    unittest.main()
