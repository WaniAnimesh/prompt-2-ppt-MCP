# LectureForge Evaluation Report

This report tracks release-over-release quality, fit calibration, and performance metrics for LectureForge using the offline evaluation harness (`scripts/eval_harness.py`) across the 50-prompt corpus (`tests/fixtures/eval_prompts.json`) and the 200-slide labeled fit calibration dataset (`tests/test_fit_calibration.py`).

## Release Comparison (`0.4.0` vs `0.5.0`)

| Metric | Target (Proposal §14.2) | Release `0.4.0` (Phase 1 Baseline) | Release `0.5.0` (Phase 2 Measured) | Notes |
|---|---|---|---|---|
| **Prompt corpus size** | 50–100 prompts | 50 prompts (synthetic baseline) | 50 prompts (`eval_prompts.json`) | 14 domains, 16:9 & 4:3, multilingual |
| **Parity violations (`validate` pass, `render` fail)** | `0` | `0` | `0` | Verified on 50-prompt corpus + 60-deck parity fuzz corpus |
| **Silent content loss types** | `0` | `0` | `0` | Capacity limits + `unknown-field` promoted to `error` in `0.5.0` |
| **First-pass validation success** | >= 80% | 100.0% (no fit check) | **94.0%** (47 / 50) | `0.5.0` fit engine catches 3 dense/4:3 decks with `text-overflow` before render |
| **Mean validate calls per deck** | <= 1.5 | 1.00 | **1.06** | Well below <= 1.5 target even with strict fit errors enabled |
| **Render success rate (of valid decks)** | 100% | 100.0% | **100.0%** (47 / 47) | Zero render failures on validated decks |
| **Overflow warnings (`text-overflow-risk`) / deck** | Tracked | Not measured (`0.4.0` had no fit engine) | **0.14** | Proactive >90% box height warnings |
| **Overflow errors (`text-overflow`) / deck** | Tracked | Not measured (`0.4.0` had no fit engine) | **0.10** | Caught in `validate` before render |
| **Validate latency (p50 / p95)** | Tracked | ~2.5 ms / ~5.0 ms | **19.84 ms / 28.02 ms** | Includes Pillow deterministic font measurement |
| **Render latency (p50 / p95)** | Tracked | ~196 ms (12-slide P1) | **178.81 ms / 218.76 ms** | Structured OOXML + provenance + deterministic ZIP |
| **200-slide fit calibration: Overflow recall** | >= 90.0% | Not built | **100.0%** (100 / 100 TP, 0 FN) | Meets ENH-02 AC-3 (>= 90%) |
| **200-slide fit calibration: False-alarm rate** | <= 10.0% | Not built | **0.0%** (0 / 100 FP, 100 TN) | Meets ENH-02 AC-3 (<= 10%) |
| **WCAG contrast compliance (default theme)** | 100% (4.5:1 / 3:1) | Failed 3 pairs (P8: 2.80, 2.61, 2.94) | **100%** (10 / 10 pairs pass) | Fixed default palette + `low-contrast` warning for user themes |
| **OOXML structure & accessibility checks** | 100% Stage 1 | 0% (Blank layout, typed `•`, no fields/lang/alt) | **100% Stage 1** | Real `a:buChar`, `slidenum`/`ftr`, `descr`, `lang`, core props, title-first order |
| **Visible source citations (P15)** | Present on cited slides | Notes only (0% visible) | **100% visible** + optional References slide | Footer citation on cited slides + `include_references_slide` |

## 200-Slide Fit Calibration Breakdown (`0.5.0`)

Measured by `tests/test_fit_calibration.py::evaluate_fit_calibration()` across 10 text-bearing slide types (`bullets`, `concept`, `two_column`, `comparison`, `process`, `equation_explanation`, `worked_example`, `exercise`, `summary`, `title`) in both `16:9` and `4:3`:

- **Total labeled slides:** 200 (100 fitting, 100 overflowing)
- **True Positives (TP):** 100
- **False Negatives (FN):** 0
- **False Positives (FP):** 0
- **True Negatives (TN):** 100
- **Overflow Recall:** `100.0%` (target `>= 90.0%`)
- **False-Alarm Rate:** `0.0%` (target `<= 10.0%`)

## Key Observations

1. **Expected Phase 2 trade-off confirmed (ENH-01 risk note):** Enabling deterministic text-fit enforcement (`text-overflow` at >100% box height) resulted in `94.0%` first-pass validation success (`0.5.0`) vs `100.0%` (`0.4.0`, blind to overflows), while keeping mean validate calls per deck at `1.06` (well within the `<= 1.5` target) and preventing overflowing slides from reaching users.
2. **Latency remains well within interactive bounds:** p95 validation is `28.02 ms` and p95 full PPTX + ZIP compilation is `218.76 ms` on Python 3.14 / Windows.
3. **Reproducing this report:** Run `python scripts/eval_harness.py --json` from the repository root.
