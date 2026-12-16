from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from pptx import Presentation

from compiler.app.export import compile_file
from compiler.app.models import PresentationSpec
from compiler.app.planner import plan_lecture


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


if __name__ == "__main__":
    unittest.main()
