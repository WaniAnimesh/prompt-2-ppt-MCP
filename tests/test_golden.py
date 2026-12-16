"""Golden XML structure tests for all 12 slide types.

Covers normal, long, extreme, and empty-list content profiles across both
16:9 and 4:3 aspect ratios, verifying XML structure, dimensions, geometry
bounds, and type-specific invariants.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from pptx import Presentation

from compiler.app.export import compile_project
from compiler.app.models import PresentationSpec
from compiler.app.render import render_presentation

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "gradient_descent.json"

ALL_SLIDE_TYPES = (
    "title",
    "section",
    "concept",
    "bullets",
    "two_column",
    "comparison",
    "process",
    "equation_explanation",
    "chart",
    "worked_example",
    "exercise",
    "summary",
)

ASPECT_RATIOS = ("16:9", "4:3")
PROFILES = ("normal", "long", "extreme", "empty_list")


def _slide_for(slide_type: str, profile: str) -> dict[str, Any]:
    """Build a valid slide dict for (slide_type, profile)."""
    if profile == "normal":
        short_text = "Core concept explanation for students."
        title = f"Normal {slide_type} slide"
        bullet_prefix = "Point"
    elif profile == "long":
        short_text = (
            "Detailed explanation covering the mathematical intuition, boundary conditions, "
            "and practical tradeoffs encountered during lecture derivations."
        )
        title = f"Long title for {slide_type} covering intuition and tradeoffs"
        bullet_prefix = "Detailed discussion item explaining the mechanism and consequence"
    elif profile == "extreme":
        short_text = " ".join(["Optimization"] * 20)
        title = f"Extreme {slide_type} slide title with dense technical terminology"
        bullet_prefix = "Extended technical observation covering convergence stability and error bounds"
    else:  # empty_list
        short_text = "Minimal text."
        title = f"Minimal {slide_type}"
        bullet_prefix = "Item"

    sid = f"s_{slide_type}_{profile}"

    if slide_type == "title":
        slide: dict[str, Any] = {"id": sid, "type": "title", "title": title}
        if profile != "empty_list":
            slide["subtitle"] = short_text
        return slide

    if slide_type == "section":
        slide = {"id": sid, "type": "section", "title": title}
        if profile != "empty_list":
            slide["subtitle"] = short_text
        return slide

    if slide_type == "concept":
        if profile == "empty_list":
            return {
                "id": sid,
                "type": "concept",
                "title": title,
                "content": [{"type": "paragraph", "text": short_text}],
                "bullets": [],
            }
        count = 4 if profile == "extreme" else 3
        return {
            "id": sid,
            "type": "concept",
            "title": title,
            "subtitle": short_text[:90],
            "content": [{"type": "paragraph", "text": short_text}],
            "bullets": [f"{bullet_prefix} {i}" for i in range(1, count + 1)],
        }

    if slide_type == "bullets":
        count = 1 if profile == "empty_list" else (6 if profile == "extreme" else 4)
        return {
            "id": sid,
            "type": "bullets",
            "title": title,
            "bullets": [f"{bullet_prefix} {i}" for i in range(1, count + 1)],
        }

    if slide_type in {"two_column", "comparison"}:
        if profile == "empty_list":
            return {
                "id": sid,
                "type": slide_type,
                "title": title,
                "columns": [
                    {"heading": "Left", "text": short_text},
                    {"heading": "Right", "text": short_text},
                ],
            }
        count = 4 if profile == "extreme" else 2
        return {
            "id": sid,
            "type": slide_type,
            "title": title,
            "columns": [
                {"heading": "Option A", "bullets": [f"{bullet_prefix} A{i}" for i in range(1, count + 1)]},
                {"heading": "Option B", "bullets": [f"{bullet_prefix} B{i}" for i in range(1, count + 1)]},
            ],
        }

    if slide_type == "process":
        count = 2 if profile == "empty_list" else (5 if profile == "extreme" else 4)
        return {
            "id": sid,
            "type": "process",
            "title": title,
            "steps": [f"Step {i}: {bullet_prefix[:24]}" for i in range(1, count + 1)],
        }

    if slide_type == "equation_explanation":
        slide = {
            "id": sid,
            "type": "equation_explanation",
            "title": title,
            "equations": [{"latex": r"\theta_{t+1} = \theta_t - \eta \nabla L(\theta_t)"}],
            "content": [] if profile == "empty_list" else [{"type": "paragraph", "text": short_text}],
        }
        return slide

    if slide_type == "chart":
        n_points = 2 if profile == "empty_list" else (8 if profile == "extreme" else 4)
        return {
            "id": sid,
            "type": "chart",
            "title": title,
            "chart": {
                "type": "line" if profile != "long" else "column",
                "categories": [f"T{i}" for i in range(n_points)],
                "series": [{"name": "Metric", "values": [float(i + 1) for i in range(n_points)]}],
            },
            "notes": "Illustrative synthetic values for golden test.",
        }

    if slide_type == "worked_example":
        count = 1 if profile == "empty_list" else (4 if profile == "extreme" else 3)
        return {
            "id": sid,
            "type": "worked_example",
            "title": title,
            "problem": short_text,
            "steps": [f"Compute step {i}" for i in range(1, count + 1)],
            "answer": "x = 42",
        }

    if slide_type == "exercise":
        slide = {
            "id": sid,
            "type": "exercise",
            "title": title,
            "prompt": short_text,
            "bullets": [] if profile == "empty_list" else [f"Hint {i}" for i in range(1, 4)],
        }
        return slide

    if slide_type == "summary":
        count = 1 if profile == "empty_list" else (4 if profile == "extreme" else 3)
        return {
            "id": sid,
            "type": "summary",
            "title": title,
            "bullets": [f"{bullet_prefix} {i}" for i in range(1, count + 1)],
        }

    raise ValueError(f"Unhandled slide_type: {slide_type}")


def _deck_for_profile(profile: str, aspect_ratio: str) -> dict[str, Any]:
    slides = [_slide_for(st, profile) for st in ALL_SLIDE_TYPES]
    return {
        "presentation": {
            "title": f"Golden {profile} ({aspect_ratio})",
            "audience": "University students",
            "slide_count": len(slides),
            "language": "English",
        },
        "theme": {
            "aspect_ratio": aspect_ratio,
        },
        "slides": slides,
        "sources": {},
    }


def _slide_all_text(slide) -> str:
    parts: list[str] = []
    for shape in slide.shapes:
        if shape.has_text_frame:
            parts.append(shape.text_frame.text)
    return "\n".join(parts)


class GoldenXMLStructureTests(unittest.TestCase):
    def test_all_12_slide_types_across_profiles_and_aspect_ratios(self):
        for aspect_ratio in ASPECT_RATIOS:
            expected_width_in = 13.333 if aspect_ratio == "16:9" else 10.0
            for profile in PROFILES:
                with self.subTest(aspect_ratio=aspect_ratio, profile=profile):
                    deck_data = _deck_for_profile(profile, aspect_ratio)
                    spec = PresentationSpec.from_dict(deck_data)
                    with tempfile.TemporaryDirectory(prefix="lf-golden-") as tmp:
                        pptx_path = Path(tmp) / "deck.pptx"
                        eq_dir = Path(tmp) / "equations"
                        eq_dir.mkdir()
                        render_presentation(spec, pptx_path, eq_dir)
                        prs = Presentation(pptx_path)

                        # Slide count and canvas dimensions
                        self.assertEqual(len(ALL_SLIDE_TYPES), len(prs.slides))
                        self.assertAlmostEqual(expected_width_in, prs.slide_width.inches, places=2)
                        self.assertAlmostEqual(7.5, prs.slide_height.inches, places=2)

                        slide_w = int(prs.slide_width)
                        slide_h = int(prs.slide_height)

                        for idx, (slide_type, slide) in enumerate(zip(ALL_SLIDE_TYPES, prs.slides)):
                            self.assertGreater(
                                len(slide.shapes),
                                0,
                                f"Slide {idx} ({slide_type}) has no shapes",
                            )
                            # Every shape must stay within the slide canvas
                            for shape in slide.shapes:
                                self.assertGreaterEqual(shape.left, 0, f"{slide_type} shape left < 0")
                                self.assertGreaterEqual(shape.top, 0, f"{slide_type} shape top < 0")
                                self.assertLessEqual(
                                    shape.left + shape.width,
                                    slide_w + 5000,
                                    f"{slide_type} shape overflows right edge",
                                )
                                self.assertLessEqual(
                                    shape.top + shape.height,
                                    slide_h + 5000,
                                    f"{slide_type} shape overflows bottom edge",
                                )

                            # Slide title must appear in the rendered text
                            rendered_text = _slide_all_text(slide)
                            expected_title = deck_data["slides"][idx]["title"]
                            self.assertIn(expected_title, rendered_text)

                            # Type-specific structural assertions
                            if slide_type == "chart":
                                self.assertTrue(
                                    any(shape.has_chart for shape in slide.shapes),
                                    "Chart slide must contain a PowerPoint chart shape",
                                )
                            elif slide_type == "equation_explanation":
                                xml_text = slide._element.xml
                                self.assertIn("descr=", xml_text, "Equation slide must carry alt text (descr)")
                            elif slide_type == "worked_example":
                                self.assertIn("x = 42", rendered_text)
                            elif slide_type == "summary":
                                for bullet in deck_data["slides"][idx]["bullets"]:
                                    self.assertIn(bullet, rendered_text)

    def test_example_deck_exact_determinism(self):
        deck = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="lf-det-a-") as dir_a, tempfile.TemporaryDirectory(
            prefix="lf-det-b-"
        ) as dir_b:
            spec = PresentationSpec.from_dict(deck)
            compile_project(spec, Path(dir_a))
            compile_project(spec, Path(dir_b))
            pptx_a = hashlib.sha256((Path(dir_a) / "lecture.pptx").read_bytes()).hexdigest()
            pptx_b = hashlib.sha256((Path(dir_b) / "lecture.pptx").read_bytes()).hexdigest()
            zip_a = hashlib.sha256((Path(dir_a) / "source_bundle.zip").read_bytes()).hexdigest()
            zip_b = hashlib.sha256((Path(dir_b) / "source_bundle.zip").read_bytes()).hexdigest()
            self.assertEqual(pptx_a, pptx_b)
            self.assertEqual(zip_a, zip_b)


if __name__ == "__main__":
    unittest.main()
