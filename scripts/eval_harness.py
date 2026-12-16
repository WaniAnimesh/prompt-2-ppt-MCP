"""Offline evaluation harness for LectureForge releases (ENH-10 Phase 2).

Runs the 50-prompt corpus in ``tests/fixtures/eval_prompts.json`` plus the
200-slide labeled fit calibration sample and reports:
- First-pass validation success rate
- Mean validate calls per deck
- Render success rate & parity violations
- Overflow warning/error counts
- p50 / p95 validate and render latencies
- 200-slide fit calibration recall and false-alarm rate
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from compiler import __version__ as LECTUREFORGE_VERSION
from compiler.app.export import compile_project
from compiler.app.models import PresentationSpec
from compiler.app.validation import validate_presentation_ir
from tests.test_fit_calibration import evaluate_fit_calibration

PROMPTS_PATH = ROOT / "tests" / "fixtures" / "eval_prompts.json"


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 2)


def build_deck_for_prompt(prompt: dict[str, Any]) -> dict[str, Any]:
    """Deterministically build a realistic Presentation IR for an evaluation prompt."""
    topic = prompt["topic"]
    audience = prompt["audience"]
    slide_count = int(prompt["slide_count"])
    aspect_ratio = prompt["aspect_ratio"]
    language = prompt["language"]
    includes_equations = bool(prompt.get("includes_equations", False))
    includes_charts = bool(prompt.get("includes_charts", False))

    slides: list[dict[str, Any]] = [
        {
            "id": "slide_001",
            "type": "title",
            "title": topic[:68],
            "subtitle": f"Core foundations for {audience}",
        }
    ]

    templates: list[dict[str, Any]] = [
        {
            "type": "concept",
            "title": f"Core intuition of {topic[:42]}",
            "subtitle": "Key mental model for the lecture.",
            "content": [{"type": "paragraph", "text": f"{topic} provides a structured framework for analyzing real problems."}],
            "bullets": ["Clear problem formulation", "Measurable assumptions", "Practical interpretation"],
            "sources": ["src_001"],
        },
        {
            "type": "bullets",
            "title": "Primary principles and building blocks",
            "bullets": [
                "Define the core variables and constraints",
                "Connect intuition to formal notation",
                "Evaluate tradeoffs across realistic cases",
                "Verify assumptions before drawing conclusions",
            ],
            "sources": ["src_001"],
        },
        {
            "type": "section",
            "title": "From intuition to structured method",
            "subtitle": "Step-by-step workflow and worked analysis.",
        },
        {
            "type": "process",
            "title": "Standard analytical workflow",
            "steps": ["Formulate", "Model", "Compute", "Validate", "Interpret"],
        },
        {
            "type": "comparison",
            "title": "Comparing baseline and refined approaches",
            "columns": [
                {"heading": "Baseline approach", "bullets": ["Simple setup", "Fast initial check", "Limited precision"]},
                {"heading": "Refined approach", "bullets": ["Higher accuracy", "Handles edge cases", "Extra tuning cost"]},
            ],
            "sources": ["src_001"],
        },
        {
            "type": "two_column",
            "title": "Theory and classroom practice",
            "columns": [
                {"heading": "Theory", "text": "Formal definitions guarantee clear scope and boundary conditions."},
                {"heading": "Practice", "text": "Worked examples build intuition and reveal failure modes early."},
            ],
        },
        {
            "type": "worked_example",
            "title": "Concrete worked example",
            "problem": f"Apply the core rule of {topic[:36]} to a small numerical case.",
            "steps": ["Identify known inputs", "Substitute into the core relation", "Simplify and check units"],
            "answer": "Verified numerical result",
            "sources": ["src_001"],
        },
        {
            "type": "exercise",
            "title": "Quick check for understanding",
            "prompt": f"Predict how changing the main parameter affects {topic[:38]}.",
            "bullets": ["State the assumption", "Trace the direction of change", "Justify in one sentence"],
        },
    ]

    if includes_equations:
        templates.insert(
            2,
            {
                "type": "equation_explanation",
                "title": "Formal mathematical relationship",
                "equations": [{"latex": r"\theta_{t+1} = \theta_t - \eta \nabla L(\theta_t)"}],
                "content": [
                    {"type": "paragraph", "text": "Each symbol corresponds to a measurable quantity in the model."},
                    {"type": "paragraph", "text": "Step size controls stability and convergence speed."},
                ],
                "sources": ["src_001"],
            },
        )

    if includes_charts:
        templates.insert(
            4,
            {
                "type": "chart",
                "title": "Illustrative trend across iterations",
                "chart": {
                    "type": "line",
                    "categories": ["0", "1", "2", "3", "4", "5"],
                    "series": [{"name": "Illustrative metric", "values": [10.0, 7.2, 5.1, 3.6, 2.5, 1.9]}],
                },
                "notes": "Illustrative synthetic values for lecture explanation.",
            },
        )

    middle_needed = max(0, slide_count - 2)
    for idx in range(middle_needed):
        tpl = json.loads(json.dumps(templates[idx % len(templates)]))
        tpl["id"] = f"slide_{idx + 2:03d}"
        slides.append(tpl)

    slides.append(
        {
            "id": f"slide_{slide_count:03d}",
            "type": "summary",
            "title": "Key takeaways",
            "bullets": [
                "Anchor definitions in concrete intuition",
                "Check assumptions and edge conditions",
                "Use structured workflows to avoid errors",
                "Connect results back to real decisions",
            ],
        }
    )

    return {
        "schema_version": 1,
        "presentation": {
            "title": topic,
            "audience": audience,
            "slide_count": len(slides),
            "language": language,
            "include_references_slide": False,
        },
        "theme": {
            "aspect_ratio": aspect_ratio,
        },
        "slides": slides,
        "sources": {
            "src_001": {
                "title": f"Foundations of {prompt['domain'].replace('_', ' ').title()}",
                "citation": "Standard Reference Textbook, 2nd Edition",
                "type": "book",
            }
        },
    }


def run_evaluation(prompts_path: Path = PROMPTS_PATH) -> dict[str, Any]:
    payload = json.loads(prompts_path.read_text(encoding="utf-8"))
    prompts = payload["prompts"]

    valid_first_pass = 0
    render_success = 0
    parity_violations = 0
    total_overflow_warnings = 0
    total_overflow_errors = 0
    validate_ms: list[float] = []
    render_ms: list[float] = []

    with tempfile.TemporaryDirectory(prefix="lf-eval-harness-") as tmp:
        tmp_root = Path(tmp)
        for prompt in prompts:
            deck = build_deck_for_prompt(prompt)

            t0 = time.perf_counter()
            val = validate_presentation_ir(deck)
            validate_ms.append((time.perf_counter() - t0) * 1000.0)

            total_overflow_warnings += sum(1 for w in val.get("warnings", []) if w.get("code") == "text-overflow-risk")
            total_overflow_errors += sum(1 for e in val.get("errors", []) if e.get("code") == "text-overflow")

            if val["valid"]:
                valid_first_pass += 1
                t1 = time.perf_counter()
                try:
                    spec = PresentationSpec.from_dict(deck)
                    compile_project(spec, tmp_root / prompt["id"])
                    render_ms.append((time.perf_counter() - t1) * 1000.0)
                    render_success += 1
                except Exception:
                    parity_violations += 1

    fit_cal = evaluate_fit_calibration()
    total = len(prompts)
    return {
        "release": LECTUREFORGE_VERSION,
        "prompt_count": total,
        "first_pass_validation_success_rate": round(valid_first_pass / max(1, total), 4),
        "mean_validate_calls_per_deck": 1.0 if valid_first_pass == total else round(1.0 + (total - valid_first_pass) / max(1, total), 3),
        "render_success_rate": round(render_success / max(1, total), 4),
        "parity_violations": parity_violations,
        "overflow_warnings_per_deck": round(total_overflow_warnings / max(1, total), 3),
        "overflow_errors_per_deck": round(total_overflow_errors / max(1, total), 3),
        "validate_p50_ms": _percentile(validate_ms, 50),
        "validate_p95_ms": _percentile(validate_ms, 95),
        "render_p50_ms": _percentile(render_ms, 50),
        "render_p95_ms": _percentile(render_ms, 95),
        "fit_calibration": fit_cal,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run LectureForge offline evaluation harness.")
    parser.add_argument("--prompts", type=Path, default=PROMPTS_PATH, help="Path to eval_prompts.json")
    parser.add_argument("--json", action="store_true", help="Print compact JSON output")
    args = parser.parse_args()

    summary = run_evaluation(args.prompts)
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(f"LectureForge {summary['release']} Evaluation Summary ({summary['prompt_count']} prompts)")
        print(f"  First-pass validation success : {summary['first_pass_validation_success_rate'] * 100:.1f}%")
        print(f"  Render success                : {summary['render_success_rate'] * 100:.1f}%")
        print(f"  Parity violations             : {summary['parity_violations']}")
        print(f"  Overflow warnings / errors    : {summary['overflow_warnings_per_deck']} / {summary['overflow_errors_per_deck']} per deck")
        print(f"  Validate latency p50 / p95    : {summary['validate_p50_ms']} ms / {summary['validate_p95_ms']} ms")
        print(f"  Render latency p50 / p95      : {summary['render_p50_ms']} ms / {summary['render_p95_ms']} ms")
        cal = summary["fit_calibration"]
        print(f"  200-slide fit calibration     : recall={cal['recall'] * 100:.1f}%, false_alarm={cal['false_alarm_rate'] * 100:.1f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
