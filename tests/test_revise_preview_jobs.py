"""Phase 3 tests for slide-level revisions (ENH-07), visual preview (ENH-03),
async job execution, and multi-instance 100-parallel-renders concurrency (ENH-08).
"""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import json
import tempfile
import unittest
from pathlib import Path

from compiler.app.mcp_server import configure_service, mcp
from compiler.app.mcp_service import PresentationService

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "gradient_descent.json"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _load_example() -> dict:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


class RevisePreviewJobsTests(unittest.IsolatedAsyncioTestCase):
    async def test_revise_slides_operations_dry_run_size_and_errors(self):
        from mcp import Client

        with tempfile.TemporaryDirectory(prefix="lf-revise-") as tmp:
            configure_service(tmp)
            deck = _load_example()
            full_ir_bytes = len(json.dumps(deck).encode("utf-8"))

            async with Client(mcp) as client:
                r1 = await client.call_tool("render_presentation", {"presentation": deck})
                self.assertFalse(r1.is_error)
                project_id = r1.structured_content["project_id"]

                # 1. Single-slide replace payload must be <= 15% of full IR size (ENH-07 AC-1)
                single_op = [
                    {
                        "op": "replace",
                        "slide_id": "slide_003",
                        "slide": {
                            "id": "slide_003",
                            "type": "bullets",
                            "title": "Three core ideas",
                            "bullets": ["Gradient points uphill", "Negative gradient points downhill"],
                        },
                    }
                ]
                op_bytes = len(json.dumps(single_op).encode("utf-8"))
                self.assertLessEqual(
                    op_bytes / full_ir_bytes,
                    0.15,
                    f"Single-slide op payload ({op_bytes} B) exceeded 15% of full IR ({full_ir_bytes} B)",
                )

                # 2. dry_run=True writes nothing
                dry = await client.call_tool(
                    "revise_slides",
                    {
                        "project_id": project_id,
                        "expected_base_version": "v1",
                        "operations": single_op,
                        "dry_run": True,
                    },
                )
                self.assertFalse(dry.is_error)
                self.assertTrue(dry.structured_content["dry_run"])
                versions_after_dry = await client.call_tool("list_versions", {"project_id": project_id})
                self.assertEqual(1, len(versions_after_dry.structured_content["versions"]))

                # 3. Apply replace -> v2 and verify untouched slides preserved
                rev2 = await client.call_tool(
                    "revise_slides",
                    {
                        "project_id": project_id,
                        "expected_base_version": "v1",
                        "operations": single_op,
                        "dry_run": False,
                    },
                )
                self.assertFalse(rev2.is_error)
                data2 = rev2.structured_content
                self.assertEqual("v2", data2["version"])
                self.assertTrue(data2["untouched_slides_preserved"])
                self.assertEqual(11, len(data2["untouched_slide_hashes"]))
                self.assertEqual(["slide_003"], [c["slide_id"] for c in data2["diff"]["changed"]])

                # 4. Stale base version rejected
                stale = await client.call_tool(
                    "revise_slides",
                    {
                        "project_id": project_id,
                        "expected_base_version": "v1",
                        "operations": single_op,
                    },
                )
                self.assertTrue(stale.is_error)
                stale_text = "".join(getattr(b, "text", "") for b in stale.content)
                self.assertIn("stale-revision", stale_text)

                # 5. Duplicate op on same slide_id rejected
                dup = await client.call_tool(
                    "revise_slides",
                    {
                        "project_id": project_id,
                        "expected_base_version": "v2",
                        "operations": [
                            {"op": "delete", "slide_id": "slide_004"},
                            {"op": "delete", "slide_id": "slide_004"},
                        ],
                    },
                )
                self.assertTrue(dup.is_error)
                dup_text = "".join(getattr(b, "text", "") for b in dup.content)
                self.assertIn("duplicate-operation", dup_text)

                # 6. insert_after, delete, move, set_theme in one revision -> v3
                multi_ops = [
                    {
                        "op": "insert_after",
                        "after_slide_id": "slide_002",
                        "slide": {
                            "id": "slide_inserted",
                            "type": "section",
                            "title": "Inserted section",
                            "subtitle": "Added via slide operation",
                        },
                    },
                    {"op": "delete", "slide_id": "slide_004"},
                    {"op": "move", "slide_id": "slide_006", "after_slide_id": "slide_003"},
                    {"op": "set_theme", "theme": {"aspect_ratio": "16:9", "primary": "#1E3A5F"}},
                ]
                rev3 = await client.call_tool(
                    "revise_slides",
                    {
                        "project_id": project_id,
                        "expected_base_version": "v2",
                        "operations": multi_ops,
                    },
                )
                self.assertFalse(rev3.is_error)
                self.assertEqual("v3", rev3.structured_content["version"])
                added_ids = [item["slide_id"] for item in rev3.structured_content["diff"]["added"]]
                removed_ids = [item["slide_id"] for item in rev3.structured_content["diff"]["removed"]]
                self.assertIn("slide_inserted", added_ids)
                self.assertIn("slide_004", removed_ids)

                # 7. revise_presentation prompt prefers revise_slides
                prompt = await client.get_prompt(
                    "revise_presentation",
                    {"project_id": project_id, "instructions": "Update slide 3 title"},
                )
                self.assertIn("revise_slides", prompt.messages[0].content.text)

    async def test_preview_presentation_caching_contact_sheet_and_async_jobs(self):
        from mcp import Client

        with tempfile.TemporaryDirectory(prefix="lf-preview-jobs-") as tmp:
            configure_service(tmp)
            deck = _load_example()

            async with Client(mcp) as client:
                # 1. Async render_presentation + get_job_status polling
                submitted = await client.call_tool(
                    "render_presentation",
                    {"presentation": deck, "async_mode": True},
                )
                self.assertFalse(submitted.is_error)
                job_id = submitted.structured_content["job_id"]
                self.assertIn("request_id", submitted.structured_content)

                result_job = None
                for _ in range(100):
                    status_res = await client.call_tool("get_job_status", {"job_id": job_id})
                    self.assertFalse(status_res.is_error)
                    st = status_res.structured_content
                    if st["status"] in {"completed", "failed"}:
                        result_job = st
                        break
                    await asyncio.sleep(0.05)

                self.assertIsNotNone(result_job)
                assert result_job is not None
                self.assertEqual("completed", result_job["status"], f"Async render failed: {result_job}")
                project_id = result_job["result"]["project_id"]

                # 2. preview_presentation (slides subset + contact_sheet)
                prev1 = await client.call_tool(
                    "preview_presentation",
                    {
                        "project_id": project_id,
                        "version": "v1",
                        "slides": [1, 2],
                        "contact_sheet": True,
                    },
                )
                self.assertFalse(prev1.is_error)
                p1 = prev1.structured_content
                self.assertIn("preview_backend", p1)
                self.assertIn("fonts_replaced", p1)
                self.assertIsInstance(p1["fonts_replaced"], list)
                self.assertEqual(2, len(p1["slides"]))
                for slide_img in p1["slides"]:
                    raw_png = base64.b64decode(slide_img["image_base64"])
                    self.assertTrue(raw_png.startswith(PNG_SIGNATURE), "Preview must be valid PNG bytes")
                self.assertIn("contact_sheet", p1)
                cs_png = base64.b64decode(p1["contact_sheet"]["image_base64"])
                self.assertTrue(cs_png.startswith(PNG_SIGNATURE), "Contact sheet must be valid PNG bytes")

                # 3. Second call hits cache
                prev2 = await client.call_tool(
                    "preview_presentation",
                    {
                        "project_id": project_id,
                        "version": "v1",
                        "slides": [1, 2],
                        "contact_sheet": True,
                    },
                )
                self.assertFalse(prev2.is_error)
                self.assertTrue(prev2.structured_content.get("cached"), "Second preview call should be cached")


class MultiInstanceConcurrencyTests(unittest.TestCase):
    def test_100_parallel_renders_across_two_instances_produce_100_unique_versions(self):
        """ENH-08 AC-3: 100 parallel renders into one project across 2 service instances."""
        minimal_deck = {
            "schema_version": 1,
            "presentation": {
                "title": "Concurrency Stress",
                "audience": "Engineers",
                "slide_count": 2,
                "language": "English",
            },
            "slides": [
                {"id": "s1", "type": "title", "title": "Concurrency Stress"},
                {"id": "s2", "type": "summary", "title": "Summary", "bullets": ["Atomic version allocation"]},
            ],
            "sources": {},
        }

        with tempfile.TemporaryDirectory(prefix="lf-concurrency-") as tmp:
            svc_a = PresentationService(tmp, max_versions_per_project=200)
            svc_b = PresentationService(tmp, max_versions_per_project=200)

            seed = svc_a.render(minimal_deck)
            project_id = seed["project_id"]
            self.assertEqual("v1", seed["version"])

            def _render_one(idx: int) -> str:
                svc = svc_a if idx % 2 == 0 else svc_b
                deck_i = json.loads(json.dumps(minimal_deck))
                deck_i["presentation"]["title"] = f"Concurrent Render {idx}"
                deck_i["slides"][0]["title"] = f"Concurrent Render {idx}"
                res = svc.render(deck_i, project_id=project_id)
                return res["version"]

            with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
                futures = [pool.submit(_render_one, i) for i in range(100)]
                versions = [f.result() for f in concurrent.futures.as_completed(futures)]

            self.assertEqual(100, len(versions))
            self.assertEqual(100, len(set(versions)), f"Duplicate versions allocated: {len(set(versions))}/100")
            expected = {f"v{n}" for n in range(2, 102)}
            self.assertEqual(expected, set(versions))

            project = svc_a.get_project(project_id)
            self.assertEqual("v101", project["current_version"])
            self.assertEqual(101, len(project["versions"]))


if __name__ == "__main__":
    unittest.main()
