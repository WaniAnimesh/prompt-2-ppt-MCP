"""Phase 3 tests for native OMML equation conversion (ENH-05).

Verifies:
- >= 95% of the 100 real lecture equations in tests/fixtures/equations_corpus.json
  convert to valid native OOXML Office Math (<m:oMathPara><m:oMath>) with zero raw
  LaTeX commands remaining in text runs.
- Rendered PPTX embeds native <m:oMathPara> + alt text (descr) with LaTeX source.
- Unsupported LaTeX commands emit `equation-fallback` naming the command.
"""

from __future__ import annotations

import json
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from pptx import Presentation

from compiler.app.export import compile_project
from compiler.app.models import PresentationSpec
from compiler.app.omml import latex_to_omml, omml_paragraph_xml

ROOT = Path(__file__).resolve().parents[1]
CORPUS_PATH = ROOT / "tests" / "fixtures" / "equations_corpus.json"
EXAMPLE = ROOT / "examples" / "gradient_descent.json"

_RAW_CMD_RE = re.compile(r"\\[A-Za-z]+")


class OmmlEquationTests(unittest.TestCase):
    def test_100_equation_corpus_achieves_at_least_95_percent_native_omml(self):
        data = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
        equations = data["equations"] if isinstance(data, dict) else data
        self.assertEqual(100, len(equations), "Corpus must contain exactly 100 equations")

        native_count = 0
        fallback_count = 0
        for item in equations:
            res = latex_to_omml(item["latex"])
            if res.is_native:
                native_count += 1
                self.assertEqual([], res.unsupported_commands)
                self.assertIn("oMathPara", res.omml_xml)
                self.assertIn("oMath", res.omml_xml)
                # Verify XML is well-formed
                wrapped = omml_paragraph_xml(res.omml_xml)
                root = ET.fromstring(wrapped)
                # Verify no raw LaTeX command leaked into <m:t> text nodes
                for elem in root.iter():
                    if elem.tag.endswith("}t") and elem.text:
                        self.assertIsNone(
                            _RAW_CMD_RE.search(elem.text),
                            f"Raw LaTeX command in <m:t> for {item['id']} ({item['latex']}): {elem.text!r}",
                        )
            else:
                fallback_count += 1
                self.assertTrue(
                    res.unsupported_commands,
                    f"Fallback equation {item['id']} must list unsupported commands",
                )

        native_rate = native_count / len(equations)
        self.assertGreaterEqual(
            native_rate,
            0.95,
            f"Native OMML conversion rate {native_rate:.2%} ({native_count}/100) is below 95% target",
        )
        self.assertGreater(fallback_count, 0, "Expected at least one complex corpus equation to exercise fallback")

    def test_rendered_pptx_embeds_native_omml_and_alt_text(self):
        deck = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        for slide in deck["slides"]:
            if slide["type"] == "equation_explanation":
                slide["equations"] = [{"latex": r"\frac{\partial L}{\partial w} = \frac{1}{n}\sum_{i=1}^{n} x_i"}]
                break

        spec = PresentationSpec.from_dict(deck)
        with tempfile.TemporaryDirectory(prefix="lf-omml-native-") as tmp:
            manifest = compile_project(spec, Path(tmp))
            eq_warnings = [w for w in manifest.get("warnings", []) if w.get("code") == "equation-fallback"]
            self.assertEqual([], eq_warnings, f"Supported equation should not fallback: {eq_warnings}")

            prs = Presentation(Path(tmp) / "lecture.pptx")
            eq_slide = prs.slides[4]
            xml_text = eq_slide._element.xml
            self.assertIn("oMathPara", xml_text, "Rendered PPTX equation slide must embed <m:oMathPara>")
            self.assertIn("oMath", xml_text)
            self.assertIn("descr=", xml_text, "Equation shape must carry alt text (descr)")
            self.assertIn("partial", xml_text, "Equation alt text must include LaTeX source")

    def test_unsupported_command_emits_equation_fallback_naming_command(self):
        deck = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        for slide in deck["slides"]:
            if slide["type"] == "equation_explanation":
                slide["equations"] = [{"latex": r"\begin{cases} x & x \ge 0 \\ -x & x < 0 \end{cases}"}]
                break

        spec = PresentationSpec.from_dict(deck)
        with tempfile.TemporaryDirectory(prefix="lf-omml-fb-") as tmp:
            manifest = compile_project(spec, Path(tmp))
            fb = [w for w in manifest.get("warnings", []) if w.get("code") == "equation-fallback"]
            self.assertTrue(fb, "Expected equation-fallback warning for \\begin{cases}")
            combined = " ".join(w.get("message", "") for w in fb)
            self.assertTrue(
                "cases" in combined or "\\begin" in combined,
                f"Fallback warning must name unsupported command, got: {combined}",
            )

            prs = Presentation(Path(tmp) / "lecture.pptx")
            xml_text = prs.slides[4]._element.xml
            self.assertIn("descr=", xml_text, "Fallback equation must still carry alt text (descr)")


if __name__ == "__main__":
    unittest.main()
