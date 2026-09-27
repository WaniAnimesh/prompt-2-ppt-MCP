from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock

from pptx import Presentation

from compiler.app.export import compile_file
from compiler.app.models import PresentationSpec
from compiler.app.planner import plan_lecture
from backend.validation_helper.handler import _canonicalize
from backend.bedrock_planner.handler import _generate_valid_candidate


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "gradient_descent.json"


class ModelTests(unittest.TestCase):
    def test_example_is_valid(self):
        spec = PresentationSpec.load(EXAMPLE)
        self.assertEqual(12, len(spec.slides))
        self.assertEqual("title", spec.slides[0].type)
        self.assertEqual("summary", spec.slides[-1].type)

    def test_duplicate_slide_ids_are_rejected(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["slides"][1]["id"] = data["slides"][0]["id"]
        with self.assertRaisesRegex(ValueError, "unique"):
            PresentationSpec.from_dict(data)

    def test_slide_count_mismatch_is_rejected(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["presentation"]["slide_count"] = 99
        with self.assertRaisesRegex(ValueError, "slide_count"):
            PresentationSpec.from_dict(data)

    def test_local_planner_honors_requested_count(self):
        for count in (6, 10, 16, 30):
            spec = plan_lecture("Signals", "engineering students", count)
            self.assertEqual(count, len(spec.slides))
            self.assertEqual("summary", spec.slides[-1].type)


class CompilerTests(unittest.TestCase):
    def test_compile_produces_complete_source_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            (output / "stale-preview.png").write_bytes(b"old preview")
            manifest = compile_file(EXAMPLE, output)
            deck = Presentation(output / "lecture.pptx")
            self.assertEqual(12, len(deck.slides))
            self.assertEqual("COMPLETED", manifest["status"])
            self.assertTrue((output / "equations" / "slide_005_equation_01.tex").is_file())
            with zipfile.ZipFile(output / "source_bundle.zip") as archive:
                names = set(archive.namelist())
            self.assertTrue({"lecture.pptx", "lecture.json", "lecture.py", "manifest.json", "validation.json"} <= names)
            self.assertNotIn("stale-preview.png", names)
            notes = deck.slides[4].notes_slide.notes_text_frame.text
            self.assertIn("[Sources]", notes)
            self.assertIn("Numerical Optimization", notes)


class CloudValidationTests(unittest.TestCase):
    def test_cloud_validator_accepts_and_canonicalizes_example(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        canonical, warnings = _canonicalize(data)
        self.assertEqual(12, canonical["presentation"]["slide_count"])
        self.assertEqual("#17324D", canonical["theme"]["primary"])
        self.assertEqual([], warnings)

    def test_cloud_validator_rejects_invalid_process(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["slides"][3]["type"] = "process"
        data["slides"][3]["steps"] = ["Only one step"]
        with self.assertRaisesRegex(ValueError, "at least two process steps"):
            _canonicalize(data)

    def test_cloud_validator_repairs_common_model_deviations(self):
        data = {
            "presentation": {"title": "Cloud Computing", "slide_count": 12},
            "theme": "TechBlue",
            "slides": [
                {"id": 1, "type": "title", "title": "Cloud Computing", "content": "An introduction"},
                {"id": 2, "type": "concept", "title": "Deploy an app", "content": "A short example"},
                {"id": 3, "type": "summary", "title": "Summary", "content": "Review the deployment decision"},
            ],
            "sources": {},
        }
        canonical, warnings = _canonicalize(data, fallback_audience="University students", repair=True)
        self.assertEqual("University students", canonical["presentation"]["audience"])
        self.assertEqual(3, canonical["presentation"]["slide_count"])
        self.assertEqual([{"type": "paragraph", "text": "An introduction"}], canonical["slides"][0]["content"])
        self.assertEqual([{"type": "paragraph", "text": "A short example"}], canonical["slides"][1]["content"])
        self.assertEqual("#17324D", canonical["theme"]["primary"])
        self.assertTrue(warnings)

    def test_cloud_validator_repairs_known_nested_aliases(self):
        data = {
            "presentation": {"title": "Signals", "audience": "Engineers", "slide_count": 3},
            "slides": [
                {"id": "s1", "type": "title", "title": "Signals"},
                {"id": "s2", "type": "two_column", "title": "Compare", "columns": [
                    {"title": "Time", "content": "Amplitude over time"},
                    {"title": "Frequency", "content": ["Magnitude", "Phase"]},
                ]},
                {"id": "s3", "type": "summary", "title": "Summary", "bullets": ["Use both views"]},
            ],
            "sources": {},
        }
        canonical, warnings = _canonicalize(data, repair=True)
        self.assertEqual("Time", canonical["slides"][1]["columns"][0]["heading"])
        self.assertEqual("Amplitude over time", canonical["slides"][1]["columns"][0]["text"])
        self.assertEqual(["Magnitude", "Phase"], canonical["slides"][1]["columns"][1]["bullets"])
        self.assertTrue(warnings)

    def test_cloud_validator_repairs_chart_library_aliases(self):
        data = {
            "presentation": {"title": "Metrics", "audience": "Engineers", "slide_count": 3},
            "slides": [
                {"id": "s1", "type": "title", "title": "Metrics"},
                {"id": "s2", "type": "chart", "title": "Illustrative trend", "chart": {
                    "type": "bar", "labels": ["A", "B"],
                    "datasets": [{"label": "Synthetic score", "data": [1, 2]}],
                }, "notes": "Synthetic values for explanation only."},
                {"id": "s3", "type": "summary", "title": "Summary", "bullets": ["Interpret provenance"]},
            ],
            "sources": {},
        }
        canonical, warnings = _canonicalize(data, repair=True)
        chart = canonical["slides"][1]["chart"]
        self.assertEqual("column", chart["type"])
        self.assertEqual(["A", "B"], chart["categories"])
        self.assertEqual({"name": "Synthetic score", "values": [1, 2]}, chart["series"][0])
        self.assertTrue(warnings)

    def test_cloud_validator_rejects_render_empty_slide_payloads(self):
        invalid_slides = [
            {"id": "s2", "type": "comparison", "title": "Empty comparison"},
            {"id": "s2", "type": "exercise", "title": "Empty exercise", "content": ["Wrong field"]},
            {"id": "s2", "type": "summary", "title": "Empty summary"},
            {"id": "s2", "type": "worked_example", "title": "No answer", "problem": "Solve", "steps": ["Work"]},
        ]
        for invalid_slide in invalid_slides:
            with self.subTest(slide_type=invalid_slide["type"]):
                data = {
                    "presentation": {"title": "Test", "audience": "Students", "slide_count": 2},
                    "slides": [{"id": "s1", "type": "title", "title": "Test"}, invalid_slide],
                    "sources": {},
                }
                with self.assertRaises(ValueError):
                    _canonicalize(data, repair=True)

    def test_compiler_model_rejects_noncanonical_nested_content(self):
        data = {
            "presentation": {"title": "Test", "audience": "Students", "slide_count": 2},
            "slides": [
                {"id": "s1", "type": "title", "title": "Test"},
                {"id": "s2", "type": "concept", "title": "Broken", "content": ["Not an object"]},
            ],
            "sources": {},
        }
        with self.assertRaisesRegex(ValueError, "content"):
            PresentationSpec.from_dict(data)


class BedrockGenerationTests(unittest.TestCase):
    def test_invalid_first_response_is_retried_with_validation_feedback(self):
        invalid = {
            "presentation": {"title": "Signals", "audience": "Engineers", "slide_count": 2},
            "slides": [
                {"id": "s1", "type": "title", "title": "Signals"},
                {"id": "s2", "type": "summary", "title": "Empty summary"},
            ],
            "sources": {},
        }
        valid = {
            "presentation": {"title": "Signals", "audience": "Engineers", "slide_count": 2},
            "slides": [
                {"id": "s1", "type": "title", "title": "Signals"},
                {"id": "s2", "type": "summary", "title": "Summary", "bullets": ["Represent and interpret signals"]},
            ],
            "sources": {},
        }
        client = Mock()
        client.converse.side_effect = [
            {"output": {"message": {"content": [{"text": json.dumps(invalid)}]}}},
            {"output": {"message": {"content": [{"text": json.dumps(valid)}]}}},
        ]
        candidate, warnings = _generate_valid_candidate(
            {"topic": "Signals", "audience": "Engineers", "slide_count": 2},
            bedrock_client=client,
            selected_model_id="test-model",
        )
        self.assertEqual(2, client.converse.call_count)
        self.assertEqual(["Represent and interpret signals"], candidate["slides"][1]["bullets"])
        retry_messages = client.converse.call_args_list[1].kwargs["messages"]
        self.assertIn("summary requires bullets or content", retry_messages[-1]["content"][0]["text"])
        self.assertEqual([], warnings)

    def test_requested_slide_count_mismatch_triggers_bedrock_retry(self):
        short = {
            "presentation": {"title": "Signals", "audience": "Engineers", "slide_count": 2},
            "slides": [
                {"id": "s1", "type": "title", "title": "Signals"},
                {"id": "s2", "type": "summary", "title": "Summary", "bullets": ["Review"]},
            ],
            "sources": {},
        }
        complete = {
            "presentation": {"title": "Signals", "audience": "Engineers", "slide_count": 3},
            "slides": [
                {"id": "s1", "type": "title", "title": "Signals"},
                {"id": "s2", "type": "concept", "title": "Represent", "content": [{"type": "paragraph", "text": "A signal carries information."}]},
                {"id": "s3", "type": "summary", "title": "Summary", "bullets": ["Represent and interpret"]},
            ],
            "sources": {},
        }
        client = Mock()
        client.converse.side_effect = [
            {"output": {"message": {"content": [{"text": json.dumps(short)}]}}},
            {"output": {"message": {"content": [{"text": json.dumps(complete)}]}}},
        ]
        candidate, _ = _generate_valid_candidate(
            {"topic": "Signals", "audience": "Engineers", "slide_count": 3},
            bedrock_client=client,
            selected_model_id="test-model",
        )
        self.assertEqual(3, len(candidate["slides"]))
        self.assertEqual(2, client.converse.call_count)


if __name__ == "__main__":
    unittest.main()
