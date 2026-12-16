"""Deterministic text-fit estimator and WCAG contrast engine (ENH-02)."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING

from PIL import ImageFont

from .errors import ValidationIssue, json_pointer
from .limits import (
    FIT_ERROR_RATIO,
    FIT_WARNING_RATIO,
    SLIDE_DIMENSIONS,
    SLIDE_LAYOUT_RULES,
    WCAG_LARGE_TEXT_MIN_RATIO,
    WCAG_NORMAL_TEXT_MIN_RATIO,
)

if TYPE_CHECKING:
    from .models import PresentationSpec, SlideSpec, ThemeSpec

# 10x scale factor for sub-pixel FreeType precision (1 inch = 72 pt = 720 px at 10x)
_SCALE = 10
_PTS_PER_INCH = 72.0
_PX_PER_INCH = _PTS_PER_INCH * _SCALE


@dataclass(frozen=True)
class BoxFitEstimate:
    """Estimated fit metrics for one text box on a slide."""

    box_name: str
    estimated_lines: int
    estimated_height_in: float
    box_height_in: float
    fill_ratio: float
    font_pt: int
    status: str  # "ok", "risk", "overflow"


@lru_cache(maxsize=64)
def _get_font(font_pt: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Return Pillow's built-in TrueType font at 10x scale (deterministic across OSes)."""
    return ImageFont.load_default(size=max(10, int(round(font_pt * _SCALE))))


def _measure_px(text: str, font_pt: int) -> float:
    font = _get_font(font_pt)
    return float(font.getlength(text))


def estimate_paragraph_lines(text: str, box_w_in: float, font_pt: int, *, indent_in: float = 0.0, margin_in: float = 0.08) -> int:
    """Estimate wrapped line count for a single paragraph using Pillow font metrics."""
    usable_w_in = max(0.25, box_w_in - margin_in - indent_in)
    max_px = usable_w_in * _PX_PER_INCH
    total_lines = 0
    for hard_line in text.splitlines() or [""]:
        words = hard_line.split()
        if not words:
            total_lines += 1
            continue
        current = words[0]
        lines = 1
        # Handle single word longer than box width
        if _measure_px(current, font_pt) > max_px:
            extra = max(1, int(_measure_px(current, font_pt) // max_px))
            lines += extra
            current = ""
        for word in words[1:]:
            candidate = f"{current} {word}" if current else word
            if _measure_px(candidate, font_pt) <= max_px:
                current = candidate
            else:
                lines += 1
                if _measure_px(word, font_pt) > max_px:
                    lines += max(1, int(_measure_px(word, font_pt) // max_px))
                    current = ""
                else:
                    current = word
        total_lines += lines
    return max(1, total_lines)


def estimate_text_fit(
    paragraphs: list[str],
    box_w_in: float,
    box_h_in: float,
    font_pt: int,
    *,
    box_name: str = "body",
    is_bullets: bool = False,
    line_spacing: float | None = None,
    space_after_pt: float | None = None,
    margin_v_in: float = 0.08,
) -> BoxFitEstimate:
    """Estimate total text height in inches and compare against box height.

    All measurements are deterministic estimates based on Pillow's bundled FreeType font.
    """
    non_empty = [p for p in paragraphs if p is not None and str(p).strip()]
    if not non_empty:
        return BoxFitEstimate(
            box_name=box_name,
            estimated_lines=0,
            estimated_height_in=0.0,
            box_height_in=box_h_in,
            fill_ratio=0.0,
            font_pt=font_pt,
            status="ok",
        )

    ls = line_spacing if line_spacing is not None else (1.15 if is_bullets else 1.20)
    sa_pt = space_after_pt if space_after_pt is not None else (12.0 if is_bullets else 6.0)
    indent_in = 0.28 if is_bullets else 0.0

    total_lines = 0
    for para in non_empty:
        total_lines += estimate_paragraph_lines(str(para), box_w_in, font_pt, indent_in=indent_in)

    line_h_in = (font_pt / _PTS_PER_INCH) * ls
    para_gap_in = (sa_pt / _PTS_PER_INCH) * max(0, len(non_empty) - 1)
    est_h = margin_v_in + total_lines * line_h_in + para_gap_in
    ratio = est_h / max(0.05, box_h_in)

    if ratio > FIT_ERROR_RATIO:
        status = "overflow"
    elif ratio > FIT_WARNING_RATIO:
        status = "risk"
    else:
        status = "ok"

    return BoxFitEstimate(
        box_name=box_name,
        estimated_lines=total_lines,
        estimated_height_in=round(est_h, 3),
        box_height_in=round(box_h_in, 3),
        fill_ratio=round(ratio, 3),
        font_pt=font_pt,
        status=status,
    )


def fit_title_font_size(
    title: str,
    box_w_in: float,
    box_h_in: float,
    *,
    base_pt: int = 30,
    min_pt: int = 18,
    step_pt: int = 2,
) -> int:
    """Pick the largest title font size down to min_pt that fits within the title box."""
    pt = base_pt
    while pt >= min_pt:
        est = estimate_text_fit([title], box_w_in, box_h_in, pt, box_name="title", is_bullets=False, line_spacing=1.12, space_after_pt=0.0, margin_v_in=0.04)
        if est.fill_ratio <= 1.0:
            return pt
        pt -= step_pt
    return min_pt


# --- WCAG 2.1 contrast helpers (ENH-02 step 5) ---


def _relative_luminance(hex_color: str) -> float:
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        return 0.0
    r = int(cleaned[0:2], 16) / 255.0
    g = int(cleaned[2:4], 16) / 255.0
    b = int(cleaned[4:6], 16) / 255.0

    def _linear(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * _linear(r) + 0.7152 * _linear(g) + 0.0722 * _linear(b)


def contrast_ratio(hex_a: str, hex_b: str) -> float:
    """Return WCAG 2.1 contrast ratio between two 6-digit hex colors (range 1.0 to 21.0)."""
    la = _relative_luminance(hex_a)
    lb = _relative_luminance(hex_b)
    lighter, darker = max(la, lb), min(la, lb)
    return round((lighter + 0.05) / (darker + 0.05), 2)


def choose_text_color(
    bg_hex: str,
    *,
    preferred: str | None = None,
    light: str = "FFFFFF",
    dark: str = "17212B",
    min_ratio: float = WCAG_NORMAL_TEXT_MIN_RATIO,
) -> str:
    """Choose a readable text color against bg_hex meeting min_ratio when possible."""
    if preferred and contrast_ratio(preferred, bg_hex) >= min_ratio:
        return preferred.strip().lstrip("#").upper()
    light_ratio = contrast_ratio(light, bg_hex)
    dark_ratio = contrast_ratio(dark, bg_hex)
    return (light if light_ratio >= dark_ratio else dark).strip().lstrip("#").upper()


def check_theme_contrast(theme: ThemeSpec) -> list[ValidationIssue]:
    """Check key theme color pairs against WCAG AA thresholds and emit low-contrast warnings."""
    issues: list[ValidationIssue] = []
    checks: list[tuple[str, str, str, str, float]] = [
        ("text", theme.text, "background", theme.background, WCAG_NORMAL_TEXT_MIN_RATIO),
        ("text", theme.text, "surface", theme.surface, WCAG_NORMAL_TEXT_MIN_RATIO),
        ("primary", theme.primary, "background", theme.background, WCAG_NORMAL_TEXT_MIN_RATIO),
        ("primary", theme.primary, "surface", theme.surface, WCAG_NORMAL_TEXT_MIN_RATIO),
        ("muted", theme.muted, "background", theme.background, WCAG_NORMAL_TEXT_MIN_RATIO),
        ("accent", theme.accent, "background", theme.background, WCAG_NORMAL_TEXT_MIN_RATIO),
        ("white", "FFFFFF", "primary", theme.primary, WCAG_NORMAL_TEXT_MIN_RATIO),
        ("white", "FFFFFF", "accent", theme.accent, WCAG_LARGE_TEXT_MIN_RATIO),
        ("white", "FFFFFF", "secondary", theme.secondary, WCAG_NORMAL_TEXT_MIN_RATIO),
        ("secondary", theme.secondary, "answer_box", "E6F4F1", WCAG_NORMAL_TEXT_MIN_RATIO),
    ]
    for fg_name, fg_hex, bg_name, bg_hex, min_req in checks:
        ratio = contrast_ratio(fg_hex, bg_hex)
        if ratio < min_req:
            path = f"/theme/{fg_name}" if fg_name not in {"white", "answer_box"} else f"/theme/{bg_name}"
            issues.append(
                ValidationIssue(
                    code="low-contrast",
                    severity="warning",
                    slide_id=None,
                    path=path,
                    message=(
                        f"Theme contrast between {fg_name} (#{fg_hex}) and {bg_name} (#{bg_hex}) "
                        f"is {ratio:.2f}:1, below the WCAG threshold of {min_req:.1f}:1."
                    ),
                    suggestion=f"Darken or lighten '{fg_name}' / '{bg_name}' to achieve at least {min_req:.1f}:1 contrast.",
                )
            )
    return issues


def _slide_paragraphs(slide: SlideSpec) -> list[str]:
    return [str(item["text"]) for item in slide.content if isinstance(item, dict) and item.get("text")]


def estimate_slide_fit(
    slide: SlideSpec,
    slide_index: int,
    aspect_ratio: str = "16:9",
) -> list[tuple[str, str, BoxFitEstimate]]:
    """Return a list of (field_name, box_name, BoxFitEstimate) for all text boxes on a slide."""
    slide_w, slide_h = SLIDE_DIMENSIONS.get(aspect_ratio, SLIDE_DIMENSIONS["16:9"])
    rules = SLIDE_LAYOUT_RULES.get(slide.type, {})
    boxes = rules.get("boxes", {})
    results: list[tuple[str, str, BoxFitEstimate]] = []

    def _check_box(field_name: str, box_key: str, paras: list[str], *, font_override: int | None = None, is_bullets_override: bool | None = None, fw_override: float | None = None) -> None:
        cfg = boxes.get(box_key)
        if not cfg:
            return
        bw = (fw_override if fw_override is not None else cfg["fw"]) * slide_w
        bh = cfg["fh"] * slide_h
        pt = font_override if font_override is not None else cfg["font_pt"]
        is_b = is_bullets_override if is_bullets_override is not None else bool(cfg.get("is_bullets", False))
        est = estimate_text_fit(paras, bw, bh, pt, box_name=box_key, is_bullets=is_b)
        results.append((field_name, box_key, est))

    # Title box (using the same font-size reduction rule as render.py)
    title_key = "title" if "title" in boxes else "header_title"
    if title_key in boxes:
        cfg = boxes[title_key]
        bw = cfg["fw"] * slide_w
        bh = cfg["fh"] * slide_h
        chosen_pt = fit_title_font_size(slide.title, bw, bh, base_pt=cfg["font_pt"], min_pt=cfg.get("min_font_pt", 18))
        _check_box("title", title_key, [slide.title], font_override=chosen_pt)

    paragraphs = _slide_paragraphs(slide)

    if slide.type == "title":
        if slide.subtitle:
            _check_box("subtitle", "subtitle", [slide.subtitle])

    elif slide.type == "section":
        if slide.subtitle:
            _check_box("subtitle", "subtitle", [slide.subtitle])

    elif slide.type == "bullets":
        items = slide.bullets or paragraphs
        fw_override = 0.460 if slide.image else None
        _check_box("bullets", "bullets", items, fw_override=fw_override)

    elif slide.type == "concept":
        lead = paragraphs[0] if paragraphs else slide.subtitle
        if lead:
            _check_box("content" if paragraphs else "subtitle", "lead", [lead])
        callout = slide.subtitle or (paragraphs[1] if len(paragraphs) > 1 else "")
        if callout:
            _check_box("subtitle" if slide.subtitle else "content", "callout", [callout])
        rest = paragraphs[1:] if len(paragraphs) > 1 else slide.bullets
        if rest:
            _check_box("content" if len(paragraphs) > 1 else "bullets", "side_items", rest[:4])

    elif slide.type in {"two_column", "comparison"}:
        for col_idx, col in enumerate(slide.columns[:2]):
            heading = str(col.get("heading", ""))
            if heading:
                _check_box(f"columns/{col_idx}/heading", f"column_{col_idx + 1}_heading", [heading])
            body = col.get("bullets")
            if isinstance(body, list):
                cfg = boxes["column_body"]
                est = estimate_text_fit(
                    [str(x) for x in body],
                    cfg["fw"] * slide_w,
                    cfg["fh"] * slide_h,
                    17,
                    box_name=f"column_{col_idx + 1}_body",
                    is_bullets=True,
                )
                results.append((f"columns/{col_idx}/bullets", f"column_{col_idx + 1}_body", est))
            elif col.get("text"):
                cfg = boxes["column_body"]
                est = estimate_text_fit(
                    [str(col["text"])],
                    cfg["fw"] * slide_w,
                    cfg["fh"] * slide_h,
                    19,
                    box_name=f"column_{col_idx + 1}_body",
                    is_bullets=False,
                )
                results.append((f"columns/{col_idx}/text", f"column_{col_idx + 1}_body", est))

    elif slide.type == "equation_explanation":
        explanation = paragraphs or slide.bullets
        if explanation:
            _check_box("content" if paragraphs else "bullets", "explanation", explanation)

    elif slide.type == "process":
        steps = slide.steps[:5]
        count = max(1, len(steps))
        gap_f = 0.026
        usable_f = 0.878
        box_wf = min(0.164, (usable_f - gap_f * (count - 1)) / count)
        label_wf = max(0.05, box_wf - 0.022)
        for idx, step in enumerate(steps):
            cfg = boxes["step_label"]
            est = estimate_text_fit(
                [step],
                label_wf * slide_w,
                cfg["fh"] * slide_h,
                cfg["font_pt"],
                box_name=f"step_{idx + 1}",
                is_bullets=False,
            )
            results.append((f"steps/{idx}", f"step_{idx + 1}", est))

    elif slide.type == "worked_example":
        if slide.problem:
            _check_box("problem", "problem", [slide.problem])
        if slide.steps:
            _check_box("steps", "steps", slide.steps)
        if slide.answer:
            _check_box("answer", "answer", [slide.answer])

    elif slide.type == "exercise":
        prompt_text = slide.prompt or slide.subtitle
        if prompt_text:
            _check_box("prompt", "prompt", [prompt_text])
        if slide.bullets:
            _check_box("bullets", "hints", ["  •  ".join(slide.bullets)])

    elif slide.type == "summary":
        items = slide.bullets or paragraphs
        cfg = boxes["item"]
        for idx, item in enumerate(items[:4]):
            est = estimate_text_fit(
                [item],
                cfg["fw"] * slide_w,
                cfg["fh"] * slide_h,
                cfg["font_pt"],
                box_name=f"summary_item_{idx + 1}",
                is_bullets=False,
            )
            field_prefix = "bullets" if slide.bullets else "content"
            results.append((f"{field_prefix}/{idx}", f"summary_item_{idx + 1}", est))

    elif slide.type == "image":
        if slide.image and slide.image.get("caption"):
            _check_box("image/caption", "caption", [str(slide.image["caption"])])

    elif slide.type == "code":
        if slide.code and slide.code.get("source"):
            _check_box("code/source", "code", [str(slide.code["source"])])

    elif slide.type == "callout":
        if slide.callout and slide.callout.get("text"):
            _check_box("callout/text", "callout_body", [str(slide.callout["text"])])
        elif slide.subtitle:
            _check_box("subtitle", "callout_body", [slide.subtitle])
        elif paragraphs:
            _check_box("content", "callout_body", paragraphs)
        elif slide.bullets:
            _check_box("bullets", "callout_body", slide.bullets, is_bullets_override=True)

    elif slide.type == "agenda":
        items = slide.bullets or slide.steps
        if items:
            _check_box("bullets" if slide.bullets else "steps", "agenda_items", items)

    return results


def validate_presentation_fit(spec: PresentationSpec) -> list[ValidationIssue]:
    """Run deterministic text-fit and WCAG contrast checks on a PresentationSpec."""
    issues: list[ValidationIssue] = []
    issues.extend(check_theme_contrast(spec.theme))

    for slide_index, slide in enumerate(spec.slides):
        for field_rel, box_name, est in estimate_slide_fit(slide, slide_index, spec.theme.aspect_ratio):
            if est.status == "overflow":
                pct = int(round(est.fill_ratio * 100))
                path_parts: list[str | int] = ["slides", slide_index, *field_rel.split("/")]
                issues.append(
                    ValidationIssue(
                        code="text-overflow",
                        severity="error",
                        slide_id=slide.id,
                        path=json_pointer(*path_parts),
                        message=(
                            f"Estimated text height ({est.estimated_height_in:.2f} in, ~{pct}% of box) "
                            f"exceeds box '{box_name}' ({est.box_height_in:.2f} in) on slide '{slide.id}' "
                            f"(Pillow metric estimate)."
                        ),
                        suggestion=f"Shorten text in '{box_name}' or split slide '{slide.id}'.",
                    )
                )
            elif est.status == "risk":
                pct = int(round(est.fill_ratio * 100))
                path_parts = ["slides", slide_index, *field_rel.split("/")]
                issues.append(
                    ValidationIssue(
                        code="text-overflow-risk",
                        severity="warning",
                        slide_id=slide.id,
                        path=json_pointer(*path_parts),
                        message=(
                            f"Estimated text height ({est.estimated_height_in:.2f} in, ~{pct}% of box) "
                            f"approaches capacity of box '{box_name}' ({est.box_height_in:.2f} in) on slide '{slide.id}' "
                            f"(Pillow metric estimate)."
                        ),
                        suggestion=f"Trim text in '{box_name}' slightly to leave margin against font differences.",
                    )
                )
    return issues


__all__ = [
    "BoxFitEstimate",
    "check_theme_contrast",
    "choose_text_color",
    "contrast_ratio",
    "estimate_paragraph_lines",
    "estimate_slide_fit",
    "estimate_text_fit",
    "fit_title_font_size",
    "validate_presentation_fit",
]
