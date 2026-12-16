"""Fit estimator calibration (200-slide labeled sample), P5 stress deck, and P8 WCAG contrast tests.

Verifies ENH-02 acceptance criteria from docs/ENHANCEMENT_PROPOSAL.md:
- AC-1: P5 stress deck returns a `text-overflow` error naming slide and box.
- AC-3: On a 200-slide labeled sample, overflow recall >= 90% and false-alarm rate <= 10%.
- AC-4: All default theme text/background pairs pass WCAG AA (4.5:1 normal, 3:1 large),
  and failing user themes emit `low-contrast` warnings.
"""

from __future__ import annotations

import copy
import json
import random
import unittest
from pathlib import Path
from typing import Any

from compiler.app.fit import (
    check_theme_contrast,
    contrast_ratio,
    estimate_slide_fit,
    fit_title_font_size,
)
from compiler.app.limits import WCAG_LARGE_TEXT_MIN_RATIO, WCAG_NORMAL_TEXT_MIN_RATIO
from compiler.app.models import SlideSpec, ThemeSpec
from compiler.app.validation import validate_presentation_ir

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "gradient_descent.json"


def build_200_slide_labeled_sample(seed: int = 20261215) -> list[tuple[SlideSpec, str, bool]]:
    """Build a deterministic 200-slide labeled dataset: (SlideSpec, aspect_ratio, expected_overflow).

    Contains 100 normal/concise slides (expected_overflow=False) and 100 clearly
    overflowing slides (expected_overflow=True) across text-bearing slide types
    and both 16:9 and 4:3 aspect ratios.
    """
    rng = random.Random(seed)
    slide_types = [
        "bullets",
        "concept",
        "two_column",
        "comparison",
        "process",
        "equation_explanation",
        "worked_example",
        "exercise",
        "summary",
        "title",
    ]
    sample: list[tuple[SlideSpec, str, bool]] = []

    long_sentence = (
        "Gradient descent iteratively updates model parameters along the negative gradient "
        "direction while balancing convergence speed, numerical stability, and step-size decay "
        "across high-dimensional non-convex loss landscapes. "
    )

    for i in range(200):
        expected_overflow = i >= 100
        slide_type = slide_types[i % len(slide_types)]
        aspect_ratio = "16:9" if (i // len(slide_types)) % 2 == 0 else "4:3"
        sid = f"cal_{i:03d}"

        if not expected_overflow:
            data = _make_fitting_slide(sid, slide_type, rng)
        else:
            data = _make_overflowing_slide(sid, slide_type, long_sentence, rng)

        spec = SlideSpec.from_dict(data, i)
        sample.append((spec, aspect_ratio, expected_overflow))

    return sample


def _make_fitting_slide(sid: str, slide_type: str, rng: random.Random) -> dict[str, Any]:
    title = f"Concise {slide_type} topic {rng.randint(1, 99)}"
    if slide_type == "title":
        return {"id": sid, "type": "title", "title": title, "subtitle": "Clear short lecture subtitle."}
    if slide_type == "bullets":
        n = rng.randint(2, 4)
        return {"id": sid, "type": "bullets", "title": title, "bullets": [f"Key point {k} explaining concept." for k in range(1, n + 1)]}
    if slide_type == "concept":
        return {
            "id": sid,
            "type": "concept",
            "title": title,
            "subtitle": "Short takeaway callout.",
            "content": [{"type": "paragraph", "text": "A brief two-sentence concept explanation for students."}],
            "bullets": ["First supporting point", "Second supporting point"],
        }
    if slide_type in {"two_column", "comparison"}:
        return {
            "id": sid,
            "type": slide_type,
            "title": title,
            "columns": [
                {"heading": "Method A", "bullets": ["Fast per step", "Low memory"]},
                {"heading": "Method B", "bullets": ["Stable updates", "High accuracy"]},
            ],
        }
    if slide_type == "process":
        n = rng.randint(3, 5)
        return {"id": sid, "type": "process", "title": title, "steps": [f"Step {k}" for k in range(1, n + 1)]}
    if slide_type == "equation_explanation":
        return {
            "id": sid,
            "type": "equation_explanation",
            "title": title,
            "equations": [{"latex": r"y = mx + b"}],
            "content": [{"type": "paragraph", "text": "m is the slope and b is the intercept."}],
        }
    if slide_type == "worked_example":
        return {
            "id": sid,
            "type": "worked_example",
            "title": title,
            "problem": "Solve 2x + 4 = 10.",
            "steps": ["Subtract 4 from both sides", "Divide both sides by 2"],
            "answer": "x = 3",
        }
    if slide_type == "exercise":
        return {
            "id": sid,
            "type": "exercise",
            "title": title,
            "prompt": "Compute the derivative of f(x) = 3x^2 + 2x.",
            "bullets": ["Apply power rule", "Check constants"],
        }
    if slide_type == "summary":
        n = rng.randint(2, 4)
        return {"id": sid, "type": "summary", "title": title, "bullets": [f"Takeaway {k}." for k in range(1, n + 1)]}
    raise ValueError(slide_type)


def _make_overflowing_slide(sid: str, slide_type: str, long_sentence: str, rng: random.Random) -> dict[str, Any]:
    title = f"Overflowing {slide_type} slide {rng.randint(1, 99)}"
    if slide_type == "title":
        return {"id": sid, "type": "title", "title": title, "subtitle": (long_sentence * 3)[:550]}
    if slide_type == "bullets":
        # P5-like 6 bullets of ~245 chars each
        bullet = (long_sentence * 2)[:245]
        return {"id": sid, "type": "bullets", "title": title, "bullets": [f"{k}. {bullet}" for k in range(1, 7)]}
    if slide_type == "concept":
        return {
            "id": sid,
            "type": "concept",
            "title": title,
            "subtitle": (long_sentence * 2)[:350],
            "content": [{"type": "paragraph", "text": (long_sentence * 5)[:950]}],
            "bullets": [(long_sentence * 2)[:240] for _ in range(4)],
        }
    if slide_type in {"two_column", "comparison"}:
        heavy = (long_sentence * 4)[:750]
        return {
            "id": sid,
            "type": slide_type,
            "title": title,
            "columns": [
                {"heading": "Dense Left", "text": heavy},
                {"heading": "Dense Right", "text": heavy},
            ],
        }
    if slide_type == "process":
        return {
            "id": sid,
            "type": "process",
            "title": title,
            "steps": [f"Step {k}: " + long_sentence[:140] for k in range(1, 6)],
        }
    if slide_type == "equation_explanation":
        return {
            "id": sid,
            "type": "equation_explanation",
            "title": title,
            "equations": [{"latex": r"\theta_{t+1} = \theta_t - \eta \nabla L(\theta_t)"}],
            "content": [{"type": "paragraph", "text": (long_sentence * 3)[:500]} for _ in range(3)],
        }
    if slide_type == "worked_example":
        return {
            "id": sid,
            "type": "worked_example",
            "title": title,
            "problem": (long_sentence * 2)[:350],
            "steps": [(long_sentence * 2)[:260] for _ in range(6)],
            "answer": (long_sentence * 2)[:350],
        }
    if slide_type == "exercise":
        return {
            "id": sid,
            "type": "exercise",
            "title": title,
            "prompt": (long_sentence * 4)[:750],
            "bullets": [long_sentence[:200] for _ in range(5)],
        }
    if slide_type == "summary":
        return {
            "id": sid,
            "type": "summary",
            "title": title,
            "bullets": [(long_sentence * 2)[:280] for _ in range(4)],
        }
    raise ValueError(slide_type)


def evaluate_fit_calibration() -> dict[str, Any]:
    """Run the fit estimator on the 200-slide labeled sample and return metrics."""
    sample = build_200_slide_labeled_sample()
    tp = fn = fp = tn = 0
    for idx, (slide, aspect_ratio, expected_overflow) in enumerate(sample):
        estimates = estimate_slide_fit(slide, idx, aspect_ratio)
        predicted_overflow = any(est.status == "overflow" for _, _, est in estimates)
        if expected_overflow and predicted_overflow:
            tp += 1
        elif expected_overflow and not predicted_overflow:
            fn += 1
        elif not expected_overflow and predicted_overflow:
            fp += 1
        else:
            tn += 1

    recall = tp / max(1, tp + fn)
    false_alarm_rate = fp / max(1, fp + tn)
    return {
        "total_slides": len(sample),
        "tp": tp,
        "fn": fn,
        "fp": fp,
        "tn": tn,
        "recall": round(recall, 4),
        "false_alarm_rate": round(false_alarm_rate, 4),
    }


class FitCalibrationTests(unittest.TestCase):
    def test_200_slide_labeled_sample_meets_recall_and_false_alarm_targets(self):
        metrics = evaluate_fit_calibration()
        self.assertEqual(200, metrics["total_slides"])
        self.assertGreaterEqual(
            metrics["recall"],
            0.90,
            f"Overflow recall {metrics['recall']:.3f} is below 0.90 target: {metrics}",
        )
        self.assertLessEqual(
            metrics["false_alarm_rate"],
            0.10,
            f"False-alarm rate {metrics['false_alarm_rate']:.3f} exceeds 0.10 target: {metrics}",
        )

    def test_p5_stress_deck_returns_text_overflow_naming_slide_and_box(self):
        deck = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        # Construct P5 stress slide: 6 bullets of 245 characters
        stress_bullet = (
            "In high-dimensional stochastic optimization, adaptive learning-rate schedules "
            "interact strongly with mini-batch variance, momentum decay, and curvature "
            "anisotropy along narrow valleys of the empirical risk surface during training."
        )[:245]
        deck["slides"][2]["bullets"] = [f"{i}. {stress_bullet}" for i in range(1, 7)]

        result = validate_presentation_ir(deck)
        self.assertFalse(result["valid"])
        overflow_errors = [e for e in result["errors"] if e["code"] == "text-overflow"]
        self.assertTrue(overflow_errors, f"Expected text-overflow error for P5 stress deck, got: {result['errors']}")
        err = overflow_errors[0]
        self.assertEqual("slide_003", err["slide_id"])
        self.assertIn("bullets", err["path"])
        self.assertIn("estimate", err["message"].lower())

    def test_72_char_title_fits_via_font_reduction_rule(self):
        wide_title = "W" * 72
        pt = fit_title_font_size(wide_title, box_w_in=11.0, box_h_in=0.95, base_pt=30, min_pt=18)
        self.assertLessEqual(pt, 30)
        self.assertGreaterEqual(pt, 18)

    def test_p8_default_theme_passes_wcag_and_low_contrast_user_theme_warns(self):
        default_theme = ThemeSpec()
        issues = check_theme_contrast(default_theme)
        self.assertEqual([], issues, f"Default theme must pass all WCAG checks, got: {issues}")

        # Explicit P8 spot checks
        self.assertGreaterEqual(contrast_ratio("FFFFFF", default_theme.accent), WCAG_LARGE_TEXT_MIN_RATIO)
        self.assertGreaterEqual(contrast_ratio(default_theme.accent, default_theme.background), WCAG_NORMAL_TEXT_MIN_RATIO)
        self.assertGreaterEqual(contrast_ratio(default_theme.secondary, "E6F4F1"), WCAG_NORMAL_TEXT_MIN_RATIO)
        self.assertGreaterEqual(contrast_ratio(default_theme.text, default_theme.background), WCAG_NORMAL_TEXT_MIN_RATIO)

        # Low-contrast user theme (old P8 accent #F97316 on #F7F7F2)
        bad_theme = ThemeSpec.from_dict({"accent": "#F97316", "background": "#F7F7F2"})
        warnings = check_theme_contrast(bad_theme)
        self.assertTrue(
            any(w.code == "low-contrast" and w.severity == "warning" for w in warnings),
            f"Expected low-contrast warning for #F97316 on #F7F7F2, got: {warnings}",
        )


if __name__ == "__main__":
    unittest.main()
