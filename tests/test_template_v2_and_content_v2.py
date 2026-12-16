"""Phase 3 tests for default_template.pptx (`template_v2`), backward-compatible
renderer profiles (`structured_v1`, `legacy_v1`), and Content model v2
(`image`, `table`, `code`, `callout`, `agenda`, expanded chart types).
"""

from __future__ import annotations

import base64
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image
from pptx import Presentation

from compiler.app.export import compile_project
from compiler.app.models import PresentationSpec
from compiler.app.validation import validate_presentation_ir

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "gradient_descent.json"
TEMPLATE_PATH = ROOT / "compiler" / "app" / "templates" / "default_template.pptx"


def _sample_png_base64() -> str:
    buf = io.BytesIO()
    img = Image.new("RGB", (16, 12), color=(23, 50, 77))
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _load_example() -> dict:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


class TemplateV2Tests(unittest.TestCase):
    def test_default_template_structure_master_theme_layouts_and_placeholders(self):
        self.assertTrue(TEMPLATE_PATH.is_file(), f"Missing default template at {TEMPLATE_PATH}")
        prs = Presentation(TEMPLATE_PATH)

        # Slide master + named layouts
        self.assertGreaterEqual(len(prs.slide_masters), 1)
        layout_names = [layout.name for layout in prs.slide_layouts]
        for expected in ("Title Slide", "Title and Content", "Section Header", "Two Content", "Title Only", "Blank"):
            self.assertIn(expected, layout_names, f"Missing layout {expected!r} in {layout_names}")

        # Verify real placeholders exist on Title Slide and Title and Content
        title_layout = next(layout for layout in prs.slide_layouts if layout.name == "Title Slide")
        self.assertGreaterEqual(len(list(title_layout.placeholders)), 2)

        # Verify theme XML has color scheme (dk1/lt1/dk2/lt2/accent1..accent6) and font scheme
        with zipfile.ZipFile(TEMPLATE_PATH) as zf:
            theme_xml = zf.read("ppt/theme/theme1.xml").decode("utf-8")
        for token in ("dk1", "lt1", "dk2", "lt2", "accent1", "accent2", "accent3", "accent4", "accent5", "accent6"):
            self.assertIn(token, theme_xml, f"Theme XML missing color slot {token}")
        self.assertIn("majorFont", theme_xml)
        self.assertIn("minorFont", theme_xml)

    def test_template_v2_uses_real_title_placeholders_and_theme_colors_fonts(self):
        deck = _load_example()
        spec = PresentationSpec.from_dict(deck)
        with tempfile.TemporaryDirectory(prefix="lf-tpl-v2-") as tmp:
            out = Path(tmp)
            manifest = compile_project(spec, out)
            self.assertEqual("template_v2", manifest["renderer_profile"])

            prs = Presentation(out / "lecture.pptx")
            self.assertEqual(12, len(prs.slides))
            for idx, slide in enumerate(prs.slides):
                # Real title placeholder must be present and populated
                self.assertIsNotNone(
                    slide.shapes.title,
                    f"Slide {idx} in template_v2 must have a real title placeholder",
                )
                self.assertTrue(
                    slide.shapes.title.text.strip(),
                    f"Slide {idx} title placeholder must be populated",
                )

            # Theme colors (schemeClr) and theme fonts (+mj-lt / +mn-lt) used in slide XML
            all_slide_xml = "\n".join(s._element.xml for s in prs.slides)
            self.assertIn("schemeClr", all_slide_xml, "template_v2 must use OOXML theme schemeClr")
            self.assertTrue(
                "+mj-lt" in all_slide_xml or "+mn-lt" in all_slide_xml,
                "template_v2 must reference theme fonts (+mj-lt / +mn-lt)",
            )

    def test_structured_v1_and_legacy_v1_profiles_remain_selectable(self):
        deck = _load_example()
        spec = PresentationSpec.from_dict(deck)
        for profile in ("structured_v1", "legacy_v1"):
            with self.subTest(renderer_profile=profile):
                with tempfile.TemporaryDirectory(prefix=f"lf-{profile}-") as tmp:
                    out = Path(tmp)
                    manifest = compile_project(spec, out, renderer_profile=profile)
                    self.assertEqual(profile, manifest["renderer_profile"])
                    with zipfile.ZipFile(out / "lecture.pptx") as zf:
                        prov = json.loads(zf.read("docProps/lectureforge-provenance.json").decode("utf-8"))
                    self.assertEqual(profile, prov["renderer_profile"])


class ContentModelV2Tests(unittest.TestCase):
    def test_image_ssrf_url_blocked_and_missing_alt_text_rejected(self):
        base = {
            "schema_version": 1,
            "presentation": {"title": "Images", "audience": "Students", "slide_count": 3, "language": "English"},
            "slides": [
                {"id": "s1", "type": "title", "title": "Images"},
                {
                    "id": "s2",
                    "type": "image",
                    "title": "Remote URL attempt",
                    "image": {
                        "url": "https://internal.example.local/secret.png",
                        "alt_text": "Should be blocked",
                    },
                },
                {"id": "s3", "type": "summary", "title": "Summary", "bullets": ["Never fetch remote URLs"]},
            ],
            "sources": {},
        }
        res = validate_presentation_ir(base)
        self.assertFalse(res["valid"])
        codes = {e["code"] for e in res["errors"]}
        self.assertIn("remote-url-disallowed", codes)

        # Missing alt_text rejected
        no_alt = json.loads(json.dumps(base))
        no_alt["slides"][1]["image"] = {"data_base64": _sample_png_base64(), "mime_type": "image/png"}
        res_no_alt = validate_presentation_ir(no_alt)
        self.assertFalse(res_no_alt["valid"])

    def test_content_model_v2_slides_and_expanded_charts_validate_and_render(self):
        png_b64 = _sample_png_base64()
        deck = {
            "schema_version": 1,
            "presentation": {
                "title": "Content Model v2 Showcase",
                "audience": "University students",
                "slide_count": 11,
                "language": "English",
            },
            "slides": [
                {"id": "s01", "type": "title", "title": "Content Model v2 Showcase", "subtitle": "Release 1.0"},
                {"id": "s02", "type": "agenda", "title": "Lecture Agenda", "bullets": ["Images", "Tables", "Code", "Charts"]},
                {
                    "id": "s03",
                    "type": "image",
                    "title": "Embedded Figure",
                    "image": {
                        "data_base64": png_b64,
                        "mime_type": "image/png",
                        "alt_text": "Navy blue sample diagram",
                        "caption": "Figure 1: Embedded base64 PNG",
                    },
                },
                {
                    "id": "s04",
                    "type": "bullets",
                    "title": "Bullets With Side Image",
                    "bullets": ["First point", "Second point", "Third point"],
                    "image": {
                        "data_base64": png_b64,
                        "mime_type": "image/png",
                        "alt_text": "Supporting side figure",
                    },
                },
                {
                    "id": "s05",
                    "type": "table",
                    "title": "Algorithm Complexity",
                    "table": {
                        "headers": ["Algorithm", "Time", "Space"],
                        "rows": [
                            ["Merge Sort", "O(n log n)", "O(n)"],
                            ["Quick Sort", "O(n log n)", "O(log n)"],
                        ],
                        "caption": "Average-case bounds",
                    },
                },
                {
                    "id": "s06",
                    "type": "code",
                    "title": "Python Implementation",
                    "code": {
                        "language": "python",
                        "source": "def step(w, grad, lr=0.1):\n    return w - lr * grad\n",
                        "caption": "Single gradient update",
                    },
                },
                {
                    "id": "s07",
                    "type": "callout",
                    "title": "Key Warning",
                    "callout": {
                        "heading": "Watch the learning rate",
                        "text": "Too large a learning rate can cause divergence.",
                        "tone": "warning",
                    },
                },
                {
                    "id": "s08",
                    "type": "chart",
                    "title": "Horizontal Bar Chart",
                    "chart": {
                        "type": "horizontal_bar",
                        "categories": ["A", "B", "C"],
                        "series": [{"name": "Score", "values": [80, 92, 74]}],
                        "x_axis_title": "Score (%)",
                        "y_axis_title": "Model",
                        "data_labels": True,
                        "number_format": "0.0",
                    },
                    "notes": "Illustrative synthetic scores.",
                },
                {
                    "id": "s09",
                    "type": "chart",
                    "title": "Stacked Bar Chart",
                    "chart": {
                        "type": "stacked_bar",
                        "categories": ["Q1", "Q2"],
                        "series": [
                            {"name": "Train", "values": [60, 70]},
                            {"name": "Eval", "values": [40, 30]},
                        ],
                    },
                    "notes": "Illustrative synthetic split.",
                },
                {
                    "id": "s10",
                    "type": "chart",
                    "title": "Pie & Scatter Coverage",
                    "chart": {
                        "type": "pie",
                        "categories": ["STEM", "Humanities", "Business"],
                        "series": [{"name": "Share", "values": [55, 25, 20]}],
                        "data_labels": True,
                    },
                    "notes": "Illustrative synthetic distribution.",
                },
                {"id": "s11", "type": "summary", "title": "Summary", "bullets": ["All v2 types rendered"]},
            ],
            "sources": {},
        }

        val = validate_presentation_ir(deck)
        self.assertTrue(val["valid"], f"Expected valid Content v2 deck, got: {val['errors']}")

        spec = PresentationSpec.from_dict(deck)
        with tempfile.TemporaryDirectory(prefix="lf-v2-content-") as tmp:
            compile_project(spec, Path(tmp))
            prs = Presentation(Path(tmp) / "lecture.pptx")
            self.assertEqual(11, len(prs.slides))

            # Image slide has alt text descr
            self.assertIn("Navy blue sample diagram", prs.slides[2]._element.xml)
            # Table slide has native PowerPoint table + descr
            self.assertTrue(any(sh.has_table for sh in prs.slides[4].shapes))
            self.assertIn("descr=", prs.slides[4]._element.xml)
            # Code slide contains source code
            code_text = "\n".join(s.text_frame.text for s in prs.slides[5].shapes if s.has_text_frame)
            self.assertIn("def step", code_text)
            # Charts rendered natively
            for chart_idx in (7, 8, 9):
                self.assertTrue(any(sh.has_chart for sh in prs.slides[chart_idx].shapes))

        # Also validate & render scatter chart
        scatter_deck = {
            "schema_version": 1,
            "presentation": {"title": "Scatter", "audience": "Students", "slide_count": 3, "language": "English"},
            "slides": [
                {"id": "s1", "type": "title", "title": "Scatter"},
                {
                    "id": "s2",
                    "type": "chart",
                    "title": "XY Scatter",
                    "chart": {
                        "type": "scatter",
                        "categories": ["1", "2", "3", "4"],
                        "series": [{"name": "Observed", "values": [1.5, 3.1, 4.8, 6.2]}],
                        "x_axis_title": "X",
                        "y_axis_title": "Y",
                    },
                    "notes": "Illustrative synthetic scatter points.",
                },
                {"id": "s3", "type": "summary", "title": "Summary", "bullets": ["Scatter supported"]},
            ],
            "sources": {},
        }
        sval = validate_presentation_ir(scatter_deck)
        self.assertTrue(sval["valid"], f"Scatter chart failed validation: {sval['errors']}")
        with tempfile.TemporaryDirectory(prefix="lf-scatter-") as tmp:
            compile_project(PresentationSpec.from_dict(scatter_deck), Path(tmp))
            prs_s = Presentation(Path(tmp) / "lecture.pptx")
            self.assertTrue(any(sh.has_chart for sh in prs_s.slides[1].shapes))


if __name__ == "__main__":
    unittest.main()
