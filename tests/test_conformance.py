"""Schema v1.0 conformance suite (ENH-01 / ENH-10 / docs/SCHEMA_POLICY.md).

Verifies Draft202012 JSON Schema, Python validator, and PPTX renderer parity
across all 17 supported slide types and all 6 chart types in both 16:9 and 4:3.
"""

from __future__ import annotations

import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

import jsonschema
from PIL import Image
from pptx import Presentation

from compiler.app.export import compile_project
from compiler.app.limits import SUPPORTED_ASPECT_RATIOS, SUPPORTED_CHART_TYPES, SUPPORTED_SLIDE_TYPES
from compiler.app.models import PresentationSpec
from compiler.app.validation import validate_presentation_ir

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "schemas" / "presentation.schema.json"


def _png_b64() -> str:
    buf = io.BytesIO()
    Image.new("RGB", (12, 12), color=(23, 50, 77)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _conformance_slide(slide_type: str, idx: int) -> dict[str, Any]:
    sid = f"conf_{idx:02d}_{slide_type}"
    title = f"Conformance {slide_type}"
    if slide_type == "title":
        return {"id": sid, "type": "title", "title": title, "subtitle": "Schema v1.0"}
    if slide_type == "section":
        return {"id": sid, "type": "section", "title": title, "subtitle": "Section break"}
    if slide_type == "concept":
        return {
            "id": sid,
            "type": "concept",
            "title": title,
            "content": [{"type": "paragraph", "text": "Concise concept definition."}],
            "bullets": ["Point A", "Point B"],
        }
    if slide_type == "bullets":
        return {"id": sid, "type": "bullets", "title": title, "bullets": ["First", "Second", "Third"]}
    if slide_type in {"two_column", "comparison"}:
        return {
            "id": sid,
            "type": slide_type,
            "title": title,
            "columns": [
                {"heading": "Left", "bullets": ["L1", "L2"]},
                {"heading": "Right", "bullets": ["R1", "R2"]},
            ],
        }
    if slide_type == "equation_explanation":
        return {
            "id": sid,
            "type": "equation_explanation",
            "title": title,
            "equations": [{"latex": r"E = mc^2"}],
            "content": [{"type": "paragraph", "text": "Mass-energy equivalence."}],
        }
    if slide_type == "chart":
        return {
            "id": sid,
            "type": "chart",
            "title": title,
            "chart": {
                "type": "column",
                "categories": ["A", "B", "C"],
                "series": [{"name": "Series", "values": [1.0, 2.0, 3.0]}],
            },
            "notes": "Illustrative synthetic data.",
        }
    if slide_type == "process":
        return {"id": sid, "type": "process", "title": title, "steps": ["Plan", "Build", "Verify"]}
    if slide_type == "worked_example":
        return {
            "id": sid,
            "type": "worked_example",
            "title": title,
            "problem": "Solve 2x = 8.",
            "steps": ["Divide by 2"],
            "answer": "x = 4",
        }
    if slide_type == "exercise":
        return {"id": sid, "type": "exercise", "title": title, "prompt": "Solve 3x = 9.", "bullets": ["Divide by 3"]}
    if slide_type == "summary":
        return {"id": sid, "type": "summary", "title": title, "bullets": ["Takeaway 1", "Takeaway 2"]}
    if slide_type == "image":
        return {
            "id": sid,
            "type": "image",
            "title": title,
            "image": {"data_base64": _png_b64(), "mime_type": "image/png", "alt_text": "Sample PNG"},
        }
    if slide_type == "table":
        return {
            "id": sid,
            "type": "table",
            "title": title,
            "table": {"headers": ["Key", "Value"], "rows": [["v", "1.0"]]},
        }
    if slide_type == "code":
        return {
            "id": sid,
            "type": "code",
            "title": title,
            "code": {"language": "python", "source": "x = 1 + 1"},
        }
    if slide_type == "callout":
        return {
            "id": sid,
            "type": "callout",
            "title": title,
            "callout": {"heading": "Note", "text": "Important takeaway.", "tone": "info"},
        }
    if slide_type == "agenda":
        return {"id": sid, "type": "agenda", "title": title, "bullets": ["Intro", "Core", "Summary"]}
    raise ValueError(f"Unknown slide type: {slide_type}")


class SchemaV1ConformanceTests(unittest.TestCase):
    def test_all_17_slide_types_conform_across_schema_validator_and_renderer(self):
        self.assertEqual(17, len(SUPPORTED_SLIDE_TYPES))
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        schema_validator = jsonschema.Draft202012Validator(schema)

        ordered_types = ["title"] + [t for t in SUPPORTED_SLIDE_TYPES if t not in {"title", "summary"}] + ["summary"]
        slides = [_conformance_slide(t, idx) for idx, t in enumerate(ordered_types)]

        for aspect_ratio in SUPPORTED_ASPECT_RATIOS:
            with self.subTest(aspect_ratio=aspect_ratio):
                deck = {
                    "schema_version": 1,
                    "presentation": {
                        "title": f"Conformance Deck ({aspect_ratio})",
                        "audience": "Engineers",
                        "slide_count": len(slides),
                        "language": "English",
                    },
                    "theme": {"aspect_ratio": aspect_ratio},
                    "slides": slides,
                    "sources": {},
                }
                schema_errors = list(schema_validator.iter_errors(deck))
                self.assertEqual([], schema_errors, f"Schema rejected conformance deck: {schema_errors}")

                val = validate_presentation_ir(deck)
                self.assertTrue(val["valid"], f"Validator rejected conformance deck: {val['errors']}")

                with tempfile.TemporaryDirectory(prefix="lf-conf-") as tmp:
                    manifest = compile_project(PresentationSpec.from_dict(deck), Path(tmp))
                    self.assertEqual("COMPLETED", manifest["status"])
                    prs = Presentation(Path(tmp) / "lecture.pptx")
                    self.assertEqual(17, len(prs.slides))

    def test_all_6_chart_types_conform_across_schema_validator_and_renderer(self):
        self.assertEqual(6, len(SUPPORTED_CHART_TYPES))
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        schema_validator = jsonschema.Draft202012Validator(schema)

        for chart_type in SUPPORTED_CHART_TYPES:
            with self.subTest(chart_type=chart_type):
                deck = {
                    "schema_version": 1,
                    "presentation": {
                        "title": f"Chart {chart_type}",
                        "audience": "Students",
                        "slide_count": 3,
                        "language": "English",
                    },
                    "slides": [
                        {"id": "s1", "type": "title", "title": f"Chart {chart_type}"},
                        {
                            "id": "s2",
                            "type": "chart",
                            "title": f"Type: {chart_type}",
                            "chart": {
                                "type": chart_type,
                                "categories": ["1", "2", "3"],
                                "series": [{"name": "Metric", "values": [10.0, 20.0, 30.0]}],
                            },
                            "notes": "Illustrative synthetic data.",
                        },
                        {"id": "s3", "type": "summary", "title": "Done", "bullets": ["Verified"]},
                    ],
                    "sources": {},
                }
                self.assertEqual([], list(schema_validator.iter_errors(deck)))
                val = validate_presentation_ir(deck)
                self.assertTrue(val["valid"], f"Validator rejected chart {chart_type}: {val['errors']}")
                with tempfile.TemporaryDirectory(prefix="lf-conf-chart-") as tmp:
                    compile_project(PresentationSpec.from_dict(deck), Path(tmp))
                    prs = Presentation(Path(tmp) / "lecture.pptx")
                    self.assertTrue(any(sh.has_chart for sh in prs.slides[1].shapes))


if __name__ == "__main__":
    unittest.main()
