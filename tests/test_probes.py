"""Permanent regression tests for Appendix A probes (P2–P19).

Each test corresponds directly to a probe in docs/ENHANCEMENT_PROPOSAL.md
Appendix A and verifies the Phase 1 contract guarantees.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import jsonschema
from pptx import Presentation

from compiler.app.errors import ALL_ERROR_CODES
from compiler.app.export import compile_project
from compiler.app.mcp_service import PresentationService
from compiler.app.models import PresentationSpec
from tests.fixtures.model_deviations import (
    DEVIATION_INVALID_SINGLE_STEP_PROCESS,
    DEVIATION_RENDER_EMPTY_SLIDES,
    p18_malformed_inputs,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "gradient_descent.json"
SCHEMA_PATH = ROOT / "schemas" / "presentation.schema.json"


def _load_example() -> dict:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


class ProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="lf-probes-")
        self.addCleanup(self.tmp.cleanup)
        self.service = PresentationService(self.tmp.name)

    # P2: Deterministic PPTX and source_bundle.zip across two renders of the same IR & provenance
    def test_p2_deterministic_pptx_and_zip_hashes(self):
        deck = _load_example()
        spec = PresentationSpec.from_dict(deck)
        with tempfile.TemporaryDirectory(prefix="lf-p2-a-") as dir_a, tempfile.TemporaryDirectory(
            prefix="lf-p2-b-"
        ) as dir_b:
            m1 = compile_project(spec, Path(dir_a), project_id="proj_" + "a" * 24, version="v1")
            m2 = compile_project(spec, Path(dir_b), project_id="proj_" + "a" * 24, version="v1")

            self.assertEqual(
                m1["files"]["lecture.pptx"],
                m2["files"]["lecture.pptx"],
                "PPTX hash must be identical across two renders of the same IR",
            )
            self.assertEqual(
                m1["files"]["source_bundle.zip"],
                m2["files"]["source_bundle.zip"],
                "source_bundle.zip hash must be identical across two renders of the same IR",
            )

    # P4: 4:3 aspect ratio passes both validate and render with geometry check passing
    def test_p4_aspect_ratio_4_3_validates_and_renders(self):
        deck = _load_example()
        deck["theme"]["aspect_ratio"] = "4:3"

        validation = self.service.validate(deck)
        self.assertTrue(validation["valid"], f"Expected valid 4:3 deck, got: {validation['errors']}")

        rendered = self.service.render(deck)
        self.assertEqual("v1", rendered["version"])

        pptx_path = (
            Path(self.tmp.name)
            / "projects"
            / rendered["project_id"]
            / "versions"
            / "v1"
            / "output"
            / "lecture.pptx"
        )
        prs = Presentation(pptx_path)
        self.assertEqual(12, len(prs.slides))
        self.assertAlmostEqual(10.0, prs.slide_width.inches, places=2)
        self.assertAlmostEqual(7.5, prs.slide_height.inches, places=2)

    # P6: Capacity limits enforced (summary >4, process >5, equation_explanation >1, concept >4)
    def test_p6_capacity_limits_return_capacity_exceeded(self):
        deck = _load_example()
        # Summary slide with 6 items (limit 4)
        deck["slides"][-1]["bullets"] = [f"Takeaway {i}" for i in range(1, 7)]
        # Process slide with 7 steps (limit 5)
        for slide in deck["slides"]:
            if slide["type"] == "process":
                slide["steps"] = [f"Step {i}" for i in range(1, 8)]
            elif slide["type"] == "equation_explanation":
                slide["equations"] = [
                    {"latex": "a = b"},
                    {"latex": "c = d"},
                    {"latex": "e = f"},
                ]
            elif slide["type"] == "concept":
                slide["bullets"] = [f"Side {i}" for i in range(1, 6)]

        result = self.service.validate(deck)
        self.assertFalse(result["valid"])
        cap_errors = [e for e in result["errors"] if e["code"] == "capacity-exceeded"]
        cap_slide_ids = {e["slide_id"] for e in cap_errors}
        self.assertIn("slide_012", cap_slide_ids)  # summary
        self.assertIn("slide_006", cap_slide_ids)  # process
        self.assertIn("slide_005", cap_slide_ids)  # equation_explanation
        self.assertIn("slide_002", cap_slide_ids)  # concept

    # P7: Unsupported LaTeX commands produce equation-fallback warning naming the command + alt text
    def test_p7_unsupported_latex_warns_and_sets_alt_text(self):
        deck = _load_example()
        latex_expr = r"\begin{cases} x & x \ge 0 \\ -x & x < 0 \end{cases}"
        for slide in deck["slides"]:
            if slide["type"] == "equation_explanation":
                slide["equations"] = [{"latex": latex_expr}]
                eq_slide_id = slide["id"]
                break

        with tempfile.TemporaryDirectory(prefix="lf-p7-") as out_dir:
            manifest = compile_project(PresentationSpec.from_dict(deck), Path(out_dir))
            warnings = manifest.get("warnings", [])
            fb_warnings = [w for w in warnings if w.get("code") == "equation-fallback"]
            self.assertTrue(fb_warnings, f"Expected equation-fallback warning, got: {warnings}")
            combined_msg = " ".join(w.get("message", "") for w in fb_warnings)
            self.assertTrue(
                "\\begin" in combined_msg or "cases" in combined_msg,
                f"Warning should name unsupported command, got: {combined_msg}",
            )
            self.assertEqual(eq_slide_id, fb_warnings[0].get("slide_id"))

            prs = Presentation(Path(out_dir) / "lecture.pptx")
            eq_slide = prs.slides[4]
            xml_text = eq_slide._element.xml
            self.assertIn("descr=", xml_text, "Equation shape must have alt text (descr)")
            self.assertIn("cases", xml_text, "Equation alt text should include LaTeX source")

    # P9: get_project uses cached hashes (fast even with many versions)
    def test_p9_get_project_uses_cached_hashes(self):
        deck = _load_example()
        first = self.service.render(deck)
        project_id = first["project_id"]
        current = first["version"]

        # Create 15 versions total
        for i in range(2, 16):
            revised = copy.deepcopy(deck)
            revised["presentation"]["title"] = f"Gradient Descent v{i}"
            revised["slides"][0]["title"] = f"Gradient Descent v{i}"
            res = self.service.render(revised, project_id=project_id, expected_base_version=current)
            current = res["version"]

        # Verify get_project does not re-hash files on disk when hashes are cached
        with patch("compiler.app.mcp_service._sha256", side_effect=AssertionError("Should use cached hashes")):
            t0 = time.perf_counter()
            project = self.service.get_project(project_id)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertEqual("v15", project["current_version"])
        self.assertEqual(15, len(project["versions"]))
        # Sanity check latency (generous threshold for CI/Windows jitter)
        self.assertLess(elapsed_ms, 500.0, f"get_project took too long: {elapsed_ms:.1f} ms")

    # P11: Unknown fields return unknown-field errors in 0.5+/1.0 with suggestions
    def test_p11_unknown_fields_error_with_suggestions(self):
        deck = _load_example()
        deck["slides"][1]["speaker_notes"] = "Remember to pause for questions."
        deck["slides"][1]["layout"] = "wide"
        deck["slides"][1]["custom_unknown_prop"] = "extra"

        result = self.service.validate(deck)
        self.assertFalse(result["valid"], "Unknown fields must be errors in 0.5+/1.0")
        unknown = [e for e in result["errors"] if e["code"] == "unknown-field"]
        paths = {e["path"]: e for e in unknown}

        self.assertIn("/slides/1/speaker_notes", paths)
        self.assertIn("notes", paths["/slides/1/speaker_notes"]["suggestion"])
        self.assertEqual("slide_002", paths["/slides/1/speaker_notes"]["slide_id"])
        self.assertIn("/slides/1/layout", paths)
        self.assertIn("/slides/1/custom_unknown_prop", paths)

    # P12: 3 independent errors in one deck return all 3 in one call
    def test_p12_multiple_independent_errors_returned_together(self):
        deck = _load_example()
        # Error 1: duplicate slide ID on slide 2
        deck["slides"][1]["id"] = deck["slides"][0]["id"]
        # Error 2: summary exceeds capacity (6 bullets)
        deck["slides"][-1]["bullets"] = [f"Item {i}" for i in range(6)]
        # Error 3: chart with NaN value
        for slide in deck["slides"]:
            if slide["type"] == "chart":
                slide["chart"]["series"][0]["values"][0] = float("nan")

        result = self.service.validate(deck)
        self.assertFalse(result["valid"])
        self.assertGreaterEqual(len(result["errors"]), 3, f"Expected >=3 errors, got: {result['errors']}")

        codes = {e["code"] for e in result["errors"]}
        self.assertIn("duplicate-slide-id", codes)
        self.assertIn("capacity-exceeded", codes)
        self.assertIn("non-finite-number", codes)

        for err in result["errors"]:
            for key in ("code", "severity", "slide_id", "path", "message", "suggestion"):
                self.assertIn(key, err)
            self.assertIn(err["code"], ALL_ERROR_CODES)
            self.assertTrue(err["path"].startswith("/"))

    # P13: Schema and Python validator agree on slide_count and constraints
    def test_p13_schema_and_validator_agree_on_slide_count(self):
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        validator = jsonschema.Draft202012Validator(schema)

        deck_without_count = _load_example()
        del deck_without_count["presentation"]["slide_count"]

        schema_valid = validator.is_valid(deck_without_count)
        py_result = self.service.validate(deck_without_count)
        self.assertEqual(
            schema_valid,
            py_result["valid"],
            f"Schema ({schema_valid}) and Python validator ({py_result['valid']}) disagreed on missing slide_count",
        )

    # P14: LECTUREFORGE_HOST_DATA_DIR maps host_path; unset returns relative_path without container path
    def test_p14_host_data_dir_mapping(self):
        deck = _load_example()

        # Case 1: LECTUREFORGE_HOST_DATA_DIR is set
        host_dir = "/Users/educator/lectureforge-data"
        with patch.dict(os.environ, {"LECTUREFORGE_HOST_DATA_DIR": host_dir}, clear=False):
            svc_mapped = PresentationService(self.tmp.name, expose_local_paths=True)
            rendered = svc_mapped.render(deck)
            artifact = rendered["artifacts"]["powerpoint"]
            self.assertIn("host_path", artifact)
            self.assertTrue(
                artifact["host_path"].replace("\\", "/").startswith(host_dir),
                f"Expected host_path under {host_dir}, got {artifact['host_path']}",
            )
            self.assertIn("relative_path", artifact)

        # Case 2: LECTUREFORGE_HOST_DATA_DIR is unset (container-safe default)
        env_clean = {k: v for k, v in os.environ.items() if k != "LECTUREFORGE_HOST_DATA_DIR"}
        with patch.dict(os.environ, env_clean, clear=True):
            svc_unmapped = PresentationService(self.tmp.name, expose_local_paths=True)
            rendered = svc_unmapped.render(deck)
            artifact = rendered["artifacts"]["powerpoint"]
            self.assertIn("relative_path", artifact)
            self.assertNotIn("host_path", artifact)
            # Must not leak container path when LECTUREFORGE_HOST_DATA_DIR is unset
            self.assertNotIn("file_uri", artifact)
            self.assertNotIn("path", artifact)

    # P17: >100 slides (e.g. 2,000 slides) rejected with limit-exceeded before any render work
    def test_p17_over_100_slides_rejected_before_render(self):
        slides = [{"id": "s1", "type": "title", "title": "Huge Deck"}]
        slides.extend(
            {"id": f"s{i}", "type": "bullets", "title": f"Slide {i}", "bullets": ["Point"]}
            for i in range(2, 2000)
        )
        slides.append({"id": "s2000", "type": "summary", "title": "End", "bullets": ["Done"]})
        huge_deck = {
            "presentation": {"title": "Huge Deck", "audience": "Students", "slide_count": 2000},
            "slides": slides,
            "sources": {},
        }

        t0 = time.perf_counter()
        result = self.service.validate(huge_deck)
        elapsed = time.perf_counter() - t0
        self.assertFalse(result["valid"])
        self.assertTrue(
            any(e["code"] == "limit-exceeded" for e in result["errors"]),
            f"Expected limit-exceeded error, got: {result['errors']}",
        )
        self.assertLess(elapsed, 2.0, "Rejecting 2,000 slides should be fast")

        # Also verify render rejects before invoking render_presentation
        with (
            patch("compiler.app.export.render_presentation", side_effect=AssertionError("Must not render")),
            self.assertRaises(ValueError),
        ):
            self.service.render(huge_deck)

    # P18: All 13+ malformed/unusual inputs return handled coded errors with zero unhandled exceptions
    def test_p18_malformed_inputs_never_raise_unhandled_exceptions(self):
        for name, payload in p18_malformed_inputs():
            with self.subTest(case=name):
                result = self.service.validate(payload)
                self.assertIsInstance(result, dict)
                self.assertFalse(result["valid"], f"Case {name} should be invalid")
                self.assertTrue(result["errors"], f"Case {name} should return at least one error")
                for err in result["errors"]:
                    self.assertIn(err["code"], ALL_ERROR_CODES, f"Unknown code in {name}: {err}")
                    self.assertIn("message", err)
                    self.assertIn("path", err)

        # Verify specific P18 message accuracy fixes
        d_str_count = _load_example()
        d_str_count["presentation"]["slide_count"] = "12"
        res_count = self.service.validate(d_str_count)
        self.assertFalse(res_count["valid"])
        self.assertEqual("invalid-type", res_count["errors"][0]["code"])
        self.assertNotIn("slide_count is 12, but 12 slides were supplied", res_count["errors"][0]["message"])

        d_space_id = _load_example()
        d_space_id["slides"][0]["id"] = "slide 1"
        res_id = self.service.validate(d_space_id)
        self.assertFalse(res_id["valid"])
        self.assertEqual("invalid-value", res_id["errors"][0]["code"])
        self.assertNotEqual("id is required", res_id["errors"][0]["message"])

        # Also check AWS-era render-empty and single-step process deviations
        for invalid_slide in DEVIATION_RENDER_EMPTY_SLIDES:
            with self.subTest(empty_slide=invalid_slide["type"]):
                deck = {
                    "presentation": {"title": "Test", "audience": "Students", "slide_count": 2},
                    "slides": [{"id": "s1", "type": "title", "title": "Test"}, invalid_slide],
                    "sources": {},
                }
                res = self.service.validate(deck)
                self.assertFalse(res["valid"])

        res_proc = self.service.validate(DEVIATION_INVALID_SINGLE_STEP_PROCESS)
        self.assertFalse(res_proc["valid"])

    # P19: NaN / Inf chart values caught in validate before render
    def test_p19_nan_and_inf_chart_values_caught_in_validate(self):
        for bad_val in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=bad_val):
                deck = _load_example()
                for slide in deck["slides"]:
                    if slide["type"] == "chart":
                        slide["chart"]["series"][0]["values"][2] = bad_val
                result = self.service.validate(deck)
                self.assertFalse(result["valid"])
                self.assertTrue(
                    any(e["code"] == "non-finite-number" for e in result["errors"]),
                    f"Expected non-finite-number for {bad_val}, got: {result['errors']}",
                )


if __name__ == "__main__":
    unittest.main()
