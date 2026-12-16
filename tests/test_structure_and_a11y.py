"""Phase 2 tests for structured OOXML output, accessibility, provenance, diff,
signed download links, and observability endpoints (/ready, /metrics).

Covers:
- ENH-04 Stage 1: real OOXML bullets (a:buChar), slide number fields (slidenum),
  footer fields (ftr), chart/equation/shape alt text (descr) & decorative markers,
  lang attributes, core properties (title, subject, author), lf:{slide_id}:{role}
  shape names, and slide title first in reading order (spTree).
- ENH-12 short term: visible source citations (P15) and automatic References slide.
- ENH-07 Phase 2: PPTX provenance metadata, diff_versions tool, and render diff.
- ENH-06 remote: get_download_link (valid/TTL/rate-limit/audit) & /download/{token}.
- ENH-11 Phase 2: /ready and /metrics HTTP endpoints.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import logging
import tempfile
import unittest
import zipfile
from pathlib import Path
from urllib.parse import urlparse

from pptx import Presentation
from starlette.testclient import TestClient

from compiler import __version__ as PACKAGE_VERSION
from compiler.app.export import compile_project
from compiler.app.mcp_server import configure_service, get_download_manager, mcp
from compiler.app.mcp_service import PresentationService
from compiler.app.metrics import METRICS, reset_metrics
from compiler.app.models import PresentationSpec

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "gradient_descent.json"


def _load_example() -> dict:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


class StructuredOOXMLAndA11yTests(unittest.TestCase):
    def test_ooxml_bullets_fields_alt_text_lang_core_props_names_and_reading_order(self):
        deck = _load_example()
        deck["presentation"]["author"] = "Dr. Ada Lovelace"
        deck["presentation"]["language"] = "English"
        spec = PresentationSpec.from_dict(deck)

        with tempfile.TemporaryDirectory(prefix="lf-a11y-") as tmp:
            out = Path(tmp)
            manifest = compile_project(
                spec,
                out,
                project_id="proj_0123456789abcdef01234567",
                version="v1",
            )
            prs = Presentation(out / "lecture.pptx")

            # 1. Core properties + provenance
            self.assertEqual("Introduction to Gradient Descent", prs.core_properties.title)
            self.assertIn("2nd-year engineering students", prs.core_properties.subject)
            self.assertEqual("Dr. Ada Lovelace", prs.core_properties.author)
            self.assertEqual("en-US", prs.core_properties.language)

            compact_prov = json.loads(prs.core_properties.comments)
            self.assertEqual("proj_0123456789abcdef01234567", compact_prov["project_id"])
            self.assertEqual("v1", compact_prov["version"])
            self.assertIn("ir_sha256", compact_prov)
            self.assertEqual(12, compact_prov["slide_count"])

            with zipfile.ZipFile(out / "lecture.pptx") as zf:
                full_prov = json.loads(zf.read("docProps/lectureforge-provenance.json").decode("utf-8"))
            self.assertEqual("proj_0123456789abcdef01234567", full_prov["project_id"])
            self.assertEqual("v1", full_prov["version"])
            self.assertIn("ir_sha256", full_prov)
            self.assertIn("slide_hashes", full_prov)
            self.assertEqual(12, len(full_prov["slide_hashes"]))
            self.assertEqual(manifest["slide_hashes"], full_prov["slide_hashes"])

            # 2. Real OOXML bullets (a:buChar) on bullets slide (index 2) — NOT typed "•  "
            bullets_slide = prs.slides[2]
            bullets_xml = bullets_slide._element.xml
            self.assertIn("buChar", bullets_xml, "Bullets slide must use real OOXML <a:buChar>")
            for shape in bullets_slide.shapes:
                if shape.has_text_frame:
                    self.assertNotIn("•  ", shape.text_frame.text, "Must not use literal typed bullet prefix")

            # 3. Slide number fields (type="slidenum") and footer fields (type="ftr")
            self.assertIn('type="slidenum"', bullets_xml, "Slide must use real <a:fld type=\"slidenum\">")
            self.assertIn('type="ftr"', bullets_xml, "Slide must use real <a:fld type=\"ftr\">")

            # 4. Language attribute (lang="en-US") on text runs
            self.assertIn('lang="en-US"', bullets_xml)

            # 5. Chart alt text (descr) on chart slide (index 6)
            chart_slide = prs.slides[6]
            chart_xml = chart_slide._element.xml
            self.assertIn("descr=", chart_xml, "Chart slide must carry alt text (descr)")

            # 6. Decorative markers on decorative shapes
            self.assertIn("decorative", bullets_xml, "Decorative shapes must carry decorative marker")

            # 7. Meaningful shape names lf:{slide_id}:{role} and title FIRST in reading order
            for idx, (slide_spec, slide) in enumerate(zip(spec.slides, prs.slides)):
                names = [shape.name for shape in slide.shapes]
                self.assertTrue(
                    any(name.startswith(f"lf:{slide_spec.id}:") for name in names),
                    f"Slide {idx} shapes should use lf:{slide_spec.id}:<role> naming, got {names}",
                )
                first_named_title = names[0]
                self.assertEqual(
                    f"lf:{slide_spec.id}:title",
                    first_named_title,
                    f"Slide {idx} ({slide_spec.type}) must place title shape first in reading order, got {names[:3]}",
                )

            # 8. P15: Visible source citation on slides that declare sources (slide_002 has src_001)
            slide_2_text = "\n".join(s.text_frame.text for s in prs.slides[1].shapes if s.has_text_frame)
            self.assertTrue(
                "Numerical Optimization" in slide_2_text or "src_001" in slide_2_text,
                f"Expected visible citation on slide 2 (P15), got: {slide_2_text!r}",
            )

    def test_automatic_references_slide_and_language_locale(self):
        deck = _load_example()
        deck["presentation"]["include_references_slide"] = True
        deck["presentation"]["language"] = "French"
        spec = PresentationSpec.from_dict(deck)

        with tempfile.TemporaryDirectory(prefix="lf-refs-") as tmp:
            out = Path(tmp)
            compile_project(spec, out)
            prs = Presentation(out / "lecture.pptx")
            # 12 original slides + 1 automatic References slide = 13
            self.assertEqual(13, len(prs.slides))
            ref_slide = prs.slides[-1]
            ref_text = "\n".join(s.text_frame.text for s in ref_slide.shapes if s.has_text_frame)
            self.assertIn("References", ref_text)
            self.assertIn("Numerical Optimization", ref_text)
            self.assertIn('lang="fr-FR"', ref_slide._element.xml)


class Phase2MCPAndHTTPEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def test_diff_versions_and_render_revision_diff(self):
        from mcp import Client

        with tempfile.TemporaryDirectory(prefix="lf-diff-") as tmp:
            configure_service(tmp)
            deck_v1 = _load_example()
            deck_v2 = copy.deepcopy(deck_v1)
            deck_v2["slides"][2]["title"] = "Updated three core ideas"
            deck_v2["slides"][2]["bullets"] = [
                "Gradient points uphill",
                "Negative gradient points downhill",
            ]

            async with Client(mcp) as client:
                r1 = await client.call_tool("render_presentation", {"presentation": deck_v1})
                self.assertFalse(r1.is_error)
                project_id = r1.structured_content["project_id"]

                r2 = await client.call_tool(
                    "render_presentation",
                    {
                        "presentation": deck_v2,
                        "project_id": project_id,
                        "expected_base_version": "v1",
                    },
                )
                self.assertFalse(r2.is_error)
                self.assertIn("diff", r2.structured_content)
                self.assertEqual("v1", r2.structured_content["base_version"])
                changed_ids = [item["slide_id"] for item in r2.structured_content["diff"]["changed"]]
                self.assertEqual(["slide_003"], changed_ids)

                # Explicit diff_versions tool call
                diff_res = await client.call_tool(
                    "diff_versions",
                    {"project_id": project_id, "from_version": "v1", "to_version": "v2"},
                )
                self.assertFalse(diff_res.is_error)
                diff_resp = diff_res.structured_content
                self.assertIn("request_id", diff_resp)
                diff_data = diff_resp["diff"]
                self.assertEqual(["slide_003"], [c["slide_id"] for c in diff_data["changed"]])
                self.assertEqual(11, len(diff_data["unchanged"]))
                self.assertIn("title", diff_data["changed"][0]["changed_fields"])
                self.assertIn("bullets", diff_data["changed"][0]["changed_fields"])

    async def test_signed_download_link_expiry_rate_limit_audit_and_http_routes(self):
        from mcp import Client

        reset_metrics()
        with tempfile.TemporaryDirectory(prefix="lf-dl-") as tmp:
            configure_service(tmp)
            dm = get_download_manager()
            dm._rate_buckets.clear()
            deck = _load_example()

            stderr_buf = io.StringIO()
            with contextlib.redirect_stderr(stderr_buf):
                async with Client(mcp) as client:
                    r1 = await client.call_tool("render_presentation", {"presentation": deck})
                    self.assertFalse(r1.is_error)
                    project_id = r1.structured_content["project_id"]

                    # Invalid TTL (> 3600s) rejected with invalid-ttl
                    bad_ttl = await client.call_tool(
                        "get_download_link",
                        {"project_id": project_id, "version": "v1", "artifact": "powerpoint", "ttl_seconds": 99999},
                    )
                    self.assertTrue(bad_ttl.is_error)
                    bad_ttl_text = "".join(getattr(b, "text", "") for b in bad_ttl.content)
                    self.assertIn("invalid-ttl", bad_ttl_text)
                    self.assertIn("request_id", bad_ttl_text)

                    # Valid short-lived link
                    link_res = await client.call_tool(
                        "get_download_link",
                        {"project_id": project_id, "version": "v1", "artifact": "powerpoint", "ttl_seconds": 600},
                    )
                    self.assertFalse(link_res.is_error)
                    link_data = link_res.structured_content
                    self.assertIn("download_url", link_data)
                    self.assertIn("expires_at", link_data)
                    self.assertIn("request_id", link_data)
                    download_url = link_data["download_url"]
                    # Must not contain usernames or bearer tokens
                    self.assertNotIn("Bearer", download_url)
                    self.assertNotIn("@", download_url)

                # Exercise HTTP routes: /ready, /metrics, /download/{token}
                app = mcp.streamable_http_app()
                with TestClient(app) as http:
                    # /ready
                    ready_resp = http.get("/ready")
                    self.assertEqual(200, ready_resp.status_code)
                    self.assertEqual("ready", ready_resp.json()["status"])

                    # /metrics
                    metrics_resp = http.get("/metrics")
                    self.assertEqual(200, metrics_resp.status_code)
                    metrics_json = metrics_resp.json()
                    self.assertEqual(PACKAGE_VERSION, metrics_json["version"])
                    self.assertIn("tool_calls_total", metrics_json["metrics"])
                    self.assertIn("tool_calls_by_tool", metrics_json["metrics"])

                    # Valid download works with NO auth header
                    path = urlparse(download_url).path
                    dl_ok = http.get(path)
                    self.assertEqual(200, dl_ok.status_code)
                    self.assertGreater(len(dl_ok.content), 1000)

                    # Invalid / tampered token -> 403
                    dl_bad = http.get("/download/not-a-valid-token")
                    self.assertEqual(403, dl_bad.status_code)

                    # Expired token -> 410
                    expired_token = dm.issue_token(
                        project_id=project_id,
                        version="v1",
                        artifact="powerpoint",
                        ttl_seconds=60,
                        now=1000.0,
                    )["token"]
                    dl_exp = http.get(f"/download/{expired_token}")
                    self.assertEqual(410, dl_exp.status_code)

                # Rate limit enforcement
                dm_strict = get_download_manager()
                orig_limit = dm_strict._explicit_rate_limit_max
                dm_strict._explicit_rate_limit_max = 1
                dm_strict.reset_rate_limits()
                try:
                    async with Client(mcp) as client:
                        first_ok = await client.call_tool(
                            "get_download_link",
                            {"project_id": project_id, "version": "v1", "artifact": "powerpoint"},
                        )
                        self.assertFalse(first_ok.is_error)
                        second_rl = await client.call_tool(
                            "get_download_link",
                            {"project_id": project_id, "version": "v1", "artifact": "powerpoint"},
                        )
                        self.assertTrue(second_rl.is_error)
                        rl_text = "".join(getattr(b, "text", "") for b in second_rl.content)
                        self.assertIn("rate-limited", rl_text)
                finally:
                    dm_strict._explicit_rate_limit_max = orig_limit
                    dm_strict.reset_rate_limits()

            # Audit log contains download_link_issued, download_served, download_rejected, and request_id
            log_output = stderr_buf.getvalue()
            self.assertIn("download_link_issued", log_output)
            self.assertIn("download_served", log_output)
            self.assertIn("download_rejected", log_output)
            self.assertIn(link_data["request_id"], log_output)


if __name__ == "__main__":
    unittest.main()
