"""Parity and schema-agreement tests for the Presentation IR contract.

Verifies two core Phase 1 invariants:
1. Parity: No IR deck that passes ``validate`` ever fails during ``render``.
2. Schema agreement: ``schemas/presentation.schema.json`` and the Python
   validator agree on a shared corpus of valid and schema-invalid decks.
"""

from __future__ import annotations

import copy
import json
import random
import tempfile
import unittest
from pathlib import Path
from typing import Any

import jsonschema

from compiler.app.export import compile_project
from compiler.app.limits import SUPPORTED_ASPECT_RATIOS, SUPPORTED_SLIDE_TYPES
from compiler.app.mcp_service import PresentationService
from compiler.app.models import PresentationSpec

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "gradient_descent.json"
SCHEMA_PATH = ROOT / "schemas" / "presentation.schema.json"


def _random_valid_slide(rng: random.Random, idx: int, slide_type: str) -> dict[str, Any]:
    sid = f"s_{idx:03d}"
    title = f"Slide {idx} ({slide_type})"
    if slide_type == "title":
        s: dict[str, Any] = {"id": sid, "type": "title", "title": title}
        if rng.random() < 0.7:
            s["subtitle"] = "Subtitle text"
        return s
    if slide_type == "section":
        return {"id": sid, "type": "section", "title": title, "subtitle": "Section overview"}
    if slide_type == "concept":
        return {
            "id": sid,
            "type": "concept",
            "title": title,
            "content": [{"type": "paragraph", "text": "Concept explanation text."}],
            "bullets": [f"Key idea {i}" for i in range(1, rng.randint(1, 4) + 1)],
        }
    if slide_type == "bullets":
        return {
            "id": sid,
            "type": "bullets",
            "title": title,
            "bullets": [f"Bullet {i}" for i in range(1, rng.randint(1, 6) + 1)],
        }
    if slide_type in {"two_column", "comparison"}:
        return {
            "id": sid,
            "type": slide_type,
            "title": title,
            "columns": [
                {"heading": "Col A", "bullets": [f"A{i}" for i in range(1, rng.randint(1, 3) + 1)]},
                {"heading": "Col B", "text": "Right column summary text."},
            ],
        }
    if slide_type == "process":
        return {
            "id": sid,
            "type": "process",
            "title": title,
            "steps": [f"Step {i}" for i in range(1, rng.randint(2, 5) + 1)],
        }
    if slide_type == "equation_explanation":
        expr = rng.choice(
            [
                r"y = mx + b",
                r"\theta_{t+1} = \theta_t - \eta \nabla L(\theta_t)",
                r"\int_0^1 \sqrt{x}\,dx = \frac{2}{3}",
            ]
        )
        return {
            "id": sid,
            "type": "equation_explanation",
            "title": title,
            "equations": [{"latex": expr}],
            "content": [{"type": "paragraph", "text": "Symbol explanation."}],
        }
    if slide_type == "chart":
        n_cats = rng.randint(2, 6)
        return {
            "id": sid,
            "type": "chart",
            "title": title,
            "chart": {
                "type": rng.choice(["line", "column"]),
                "categories": [f"C{i}" for i in range(n_cats)],
                "series": [
                    {
                        "name": "Series 1",
                        "values": [round(rng.uniform(-50.0, 100.0), 2) for _ in range(n_cats)],
                    }
                ],
            },
            "notes": "Illustrative synthetic values for demonstration.",
        }
    if slide_type == "worked_example":
        return {
            "id": sid,
            "type": "worked_example",
            "title": title,
            "problem": "Solve 2x + 3 = 7.",
            "steps": [f"Step {i}" for i in range(1, rng.randint(1, 4) + 1)],
            "answer": "x = 2",
        }
    if slide_type == "exercise":
        return {
            "id": sid,
            "type": "exercise",
            "title": title,
            "prompt": "Compute the derivative of x^3.",
            "bullets": ["Apply the power rule"],
        }
    if slide_type == "summary":
        return {
            "id": sid,
            "type": "summary",
            "title": title,
            "bullets": [f"Takeaway {i}" for i in range(1, rng.randint(1, 4) + 1)],
        }
    if slide_type == "image":
        import base64
        import io
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (8, 8), color=(23, 50, 77)).save(buf, format="PNG")
        return {
            "id": sid,
            "type": "image",
            "title": title,
            "image": {
                "data_base64": base64.b64encode(buf.getvalue()).decode("ascii"),
                "mime_type": "image/png",
                "alt_text": "Generated test image",
            },
        }
    if slide_type == "table":
        return {
            "id": sid,
            "type": "table",
            "title": title,
            "table": {"headers": ["Col 1", "Col 2"], "rows": [["A", "1"], ["B", "2"]]},
        }
    if slide_type == "code":
        return {
            "id": sid,
            "type": "code",
            "title": title,
            "code": {"language": "python", "source": "def f(x):\n    return x * 2"},
        }
    if slide_type == "callout":
        return {
            "id": sid,
            "type": "callout",
            "title": title,
            "callout": {"heading": "Key Note", "text": "Always check assumptions.", "tone": "info"},
        }
    if slide_type == "agenda":
        return {
            "id": sid,
            "type": "agenda",
            "title": title,
            "bullets": ["Part 1", "Part 2", "Part 3"],
        }
    raise ValueError(slide_type)


def _generate_valid_deck(rng: random.Random) -> dict[str, Any]:
    middle_types = [t for t in SUPPORTED_SLIDE_TYPES if t not in {"title"}]
    n_middle = rng.randint(1, 5)
    slides = [_random_valid_slide(rng, 1, "title")]
    for i in range(n_middle):
        slides.append(_random_valid_slide(rng, i + 2, rng.choice(middle_types)))
    slides.append(_random_valid_slide(rng, len(slides) + 1, rng.choice(["summary", "exercise"])))
    return {
        "presentation": {
            "title": f"Generated Deck {rng.randint(1, 9999)}",
            "audience": "Students",
            "slide_count": len(slides),
            "language": "English",
        },
        "theme": {
            "aspect_ratio": rng.choice(SUPPORTED_ASPECT_RATIOS),
        },
        "slides": slides,
        "sources": {},
    }


def _mutate_deck(rng: random.Random, deck: dict[str, Any]) -> dict[str, Any]:
    """Apply a random valid or invalid mutation to test parity & robustness."""
    d = copy.deepcopy(deck)
    mutation = rng.choice(
        [
            "none",
            "bad_aspect_ratio",
            "theme_string",
            "slide_count_mismatch",
            "slide_count_string",
            "duplicate_id",
            "space_in_id",
            "summary_overflow",
            "process_overflow",
            "equation_overflow",
            "nan_chart",
            "unknown_field",
            "empty_slides",
            "wrong_first_slide",
            "wrong_last_slide",
            "missing_title",
        ]
    )
    if mutation == "none":
        return d
    if mutation == "bad_aspect_ratio":
        d["theme"]["aspect_ratio"] = "21:9"
    elif mutation == "theme_string":
        d["theme"] = "BlueTheme"
    elif mutation == "slide_count_mismatch":
        d["presentation"]["slide_count"] = len(d["slides"]) + 3
    elif mutation == "slide_count_string":
        d["presentation"]["slide_count"] = str(len(d["slides"]))
    elif mutation == "duplicate_id" and len(d["slides"]) >= 2:
        d["slides"][1]["id"] = d["slides"][0]["id"]
    elif mutation == "space_in_id":
        d["slides"][0]["id"] = "slide 1"
    elif mutation == "summary_overflow":
        d["slides"][-1] = {
            "id": "s_sum_bad",
            "type": "summary",
            "title": "Too many takeaways",
            "bullets": [f"Item {i}" for i in range(6)],
        }
    elif mutation == "process_overflow":
        d["slides"].insert(
            1,
            {
                "id": "s_proc_bad",
                "type": "process",
                "title": "Too many steps",
                "steps": [f"Step {i}" for i in range(7)],
            },
        )
        d["presentation"]["slide_count"] = len(d["slides"])
    elif mutation == "equation_overflow":
        d["slides"].insert(
            1,
            {
                "id": "s_eq_bad",
                "type": "equation_explanation",
                "title": "Too many equations",
                "equations": [{"latex": "a=b"}, {"latex": "c=d"}],
            },
        )
        d["presentation"]["slide_count"] = len(d["slides"])
    elif mutation == "nan_chart":
        d["slides"].insert(
            1,
            {
                "id": "s_chart_nan",
                "type": "chart",
                "title": "NaN chart",
                "chart": {
                    "type": "line",
                    "categories": ["A", "B"],
                    "series": [{"name": "S", "values": [1.0, float("nan")]}],
                },
                "notes": "Synthetic data.",
            },
        )
        d["presentation"]["slide_count"] = len(d["slides"])
    elif mutation == "unknown_field":
        d["slides"][0]["speaker_notes"] = "Extra field"
    elif mutation == "empty_slides":
        d["slides"] = []
        d["presentation"]["slide_count"] = 0
    elif mutation == "wrong_first_slide":
        d["slides"][0] = {"id": "s_first_bad", "type": "bullets", "title": "Not title", "bullets": ["A"]}
    elif mutation == "wrong_last_slide":
        d["slides"][-1] = {"id": "s_last_bad", "type": "section", "title": "Not summary"}
    elif mutation == "missing_title":
        d["presentation"].pop("title", None)
    return d


class ParityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="lf-parity-")
        self.addCleanup(self.tmp.cleanup)
        self.service = PresentationService(self.tmp.name)

    def test_generated_corpus_validate_render_parity(self):
        """No deck that passes validate() may fail in compile_dict() / render."""
        rng = random.Random(20261213)
        validated_count = 0
        rendered_count = 0

        # 60 generated decks (mix of valid and mutated); every valid one must render cleanly
        for i in range(60):
            base = _generate_valid_deck(rng)
            candidate = base if i % 2 == 0 else _mutate_deck(rng, base)
            result = self.service.validate(candidate)
            validated_count += 1
            if result["valid"]:
                with tempfile.TemporaryDirectory(prefix="lf-par-out-") as out_dir:
                    try:
                        manifest = compile_project(PresentationSpec.from_dict(candidate), Path(out_dir))
                    except Exception as exc:  # pragma: no cover
                        self.fail(
                            f"Parity violation on generated deck #{i}: validate() returned valid=True "
                            f"but compile_project() raised {type(exc).__name__}: {exc}"
                        )
                    self.assertEqual("COMPLETED", manifest["status"])
                    rendered_count += 1

        self.assertEqual(60, validated_count)
        self.assertGreaterEqual(rendered_count, 30)

    def test_schema_and_python_validator_agreement_corpus(self):
        """JSON Schema and Python validator agree on a shared corpus of valid and schema-invalid decks."""
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        schema_validator = jsonschema.Draft202012Validator(schema)
        example = json.loads(EXAMPLE.read_text(encoding="utf-8"))

        # Valid decks: both schema and Python validator must accept
        valid_corpus: list[tuple[str, dict[str, Any]]] = [
            ("example_16_9", copy.deepcopy(example)),
        ]
        ex_4_3 = copy.deepcopy(example)
        ex_4_3["theme"]["aspect_ratio"] = "4:3"
        valid_corpus.append(("example_4_3", ex_4_3))

        rng = random.Random(42)
        for i in range(15):
            valid_corpus.append((f"generated_valid_{i}", _generate_valid_deck(rng)))

        for name, deck in valid_corpus:
            with self.subTest(valid_case=name):
                schema_ok = schema_validator.is_valid(deck)
                py_ok = self.service.validate(deck)["valid"]
                self.assertTrue(schema_ok, f"Schema rejected valid case {name}: {list(schema_validator.iter_errors(deck))}")
                self.assertTrue(py_ok, f"Python validator rejected valid case {name}: {self.service.validate(deck)['errors']}")

        # Schema-expressible invalid decks: both schema and Python validator must reject
        invalid_corpus: list[tuple[str, dict[str, Any]]] = []

        # Missing required presentation.title
        c1 = copy.deepcopy(example)
        del c1["presentation"]["title"]
        invalid_corpus.append(("missing_presentation_title", c1))

        # Missing required presentation.audience
        c2 = copy.deepcopy(example)
        del c2["presentation"]["audience"]
        invalid_corpus.append(("missing_presentation_audience", c2))

        # Unsupported aspect_ratio
        c3 = copy.deepcopy(example)
        c3["theme"]["aspect_ratio"] = "21:9"
        invalid_corpus.append(("bad_aspect_ratio", c3))

        # Invalid hex color
        c4 = copy.deepcopy(example)
        c4["theme"]["primary"] = "not-a-hex"
        invalid_corpus.append(("bad_hex_color", c4))

        # Slide ID with space
        c5 = copy.deepcopy(example)
        c5["slides"][0]["id"] = "slide 001"
        invalid_corpus.append(("slide_id_with_space", c5))

        # Unknown slide type
        c6 = copy.deepcopy(example)
        c6["slides"][1]["type"] = "nonexistent_type"
        invalid_corpus.append(("unknown_slide_type", c6))

        # Empty slides list
        c7 = copy.deepcopy(example)
        c7["slides"] = []
        invalid_corpus.append(("empty_slides", c7))

        # slide_count as string
        c8 = copy.deepcopy(example)
        c8["presentation"]["slide_count"] = "12"
        invalid_corpus.append(("slide_count_string", c8))

        # Theme as string
        c9 = copy.deepcopy(example)
        c9["theme"] = "TechBlue"
        invalid_corpus.append(("theme_string", c9))

        # Summary > 4 bullets (capacity-exceeded)
        c10 = copy.deepcopy(example)
        c10["slides"][-1]["bullets"] = [f"B{i}" for i in range(6)]
        invalid_corpus.append(("summary_over_capacity", c10))

        # Process > 5 steps (capacity-exceeded)
        c11 = copy.deepcopy(example)
        c11["slides"][5]["steps"] = [f"S{i}" for i in range(7)]
        invalid_corpus.append(("process_over_capacity", c11))

        # Equation explanation > 1 equation (capacity-exceeded)
        c12 = copy.deepcopy(example)
        c12["slides"][4]["equations"] = [{"latex": "a=b"}, {"latex": "c=d"}]
        invalid_corpus.append(("equation_over_capacity", c12))

        for name, deck in invalid_corpus:
            with self.subTest(invalid_case=name):
                schema_ok = schema_validator.is_valid(deck)
                py_ok = self.service.validate(deck)["valid"]
                self.assertEqual(
                    schema_ok,
                    py_ok,
                    f"Schema ({schema_ok}) and Python validator ({py_ok}) disagreed on {name}",
                )
                self.assertFalse(py_ok, f"Both should reject {name}")


if __name__ == "__main__":
    unittest.main()
