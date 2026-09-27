from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import ChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from .models import PresentationSpec, SlideSpec, ThemeSpec
from .validation import ValidationIssue, validate_content, validate_geometry


@dataclass(frozen=True)
class CompileResult:
    pptx_path: Path
    issues: list[ValidationIssue]
    equation_files: list[Path]


def _rgb(value: str) -> RGBColor:
    return RGBColor.from_string(value)


def _text_box(slide, x, y, w, h, text="", *, size=20, color="17212B", font="Aptos",
              bold=False, align=PP_ALIGN.LEFT, valign=MSO_ANCHOR.TOP, margin=0.04):
    shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    frame = shape.text_frame
    frame.clear()
    frame.margin_left = frame.margin_right = Inches(margin)
    frame.margin_top = frame.margin_bottom = Inches(margin)
    frame.vertical_anchor = valign
    frame.word_wrap = True
    paragraph = frame.paragraphs[0]
    paragraph.alignment = align
    run = paragraph.add_run()
    run.text = text
    run.font.name = font
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = _rgb(color)
    return shape


def _box(slide, x, y, w, h, fill, *, radius=True, line=None):
    kind = MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE
    shape = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid()
    shape.fill.fore_color.rgb = _rgb(fill)
    shape.line.color.rgb = _rgb(line or fill)
    return shape


def _set_background(slide, theme: ThemeSpec, color: str | None = None):
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = _rgb(color or theme.background)


def _add_header(slide, title: str, theme: ThemeSpec, number: int):
    _text_box(slide, 0.72, 0.38, 11.7, 0.58, title, size=30, color=theme.primary,
              font=theme.title_font, bold=True, valign=MSO_ANCHOR.MIDDLE)
    rule = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.74), Inches(1.04), Inches(0.75), Inches(0.055))
    rule.fill.solid(); rule.fill.fore_color.rgb = _rgb(theme.accent); rule.line.fill.background()
    _text_box(slide, 12.15, 0.43, 0.48, 0.35, f"{number:02d}", size=12, color=theme.muted,
              font=theme.body_font, align=PP_ALIGN.RIGHT)


def _add_footer(slide, spec: PresentationSpec, theme: ThemeSpec):
    _text_box(slide, 0.74, 7.13, 8.0, 0.2, spec.title, size=9, color=theme.muted, font=theme.body_font)


def _add_bullets(slide, items: list[str], x, y, w, h, theme: ThemeSpec, *, size=20, accent=None):
    frame = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)).text_frame
    frame.clear(); frame.word_wrap = True
    frame.margin_left = Inches(0.05); frame.margin_right = Inches(0.03)
    frame.margin_top = Inches(0.03); frame.margin_bottom = Inches(0.03)
    for index, item in enumerate(items):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.text = f"•  {item}"
        paragraph.level = 0
        paragraph.font.name = theme.body_font
        paragraph.font.size = Pt(size)
        paragraph.font.color.rgb = _rgb(theme.text)
        paragraph.space_after = Pt(12)
        paragraph.line_spacing = 1.08
        paragraph.font.color.rgb = _rgb(accent or theme.text)
    return frame


def _paragraphs(slide: SlideSpec) -> list[str]:
    values: list[str] = []
    for item in slide.content:
        if isinstance(item, dict) and item.get("text"):
            values.append(str(item["text"]))
        elif isinstance(item, str):
            values.append(item)
    return values


LATEX_REPLACEMENTS = {
    r"\theta": "θ", r"\eta": "η", r"\alpha": "α", r"\beta": "β", r"\gamma": "γ",
    r"\nabla": "∇", r"\partial": "∂", r"\sum": "Σ", r"\infty": "∞", r"\rightarrow": "→",
    r"\leq": "≤", r"\geq": "≥", r"\times": "×", r"\cdot": "·", r"\hat y": "ŷ",
}

SUBSCRIPT = str.maketrans("0123456789+-=()tni", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₜₙᵢ")
SUPERSCRIPT = str.maketrans("0123456789+-=()n", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿ")


def latex_to_display(latex: str) -> str:
    value = latex.replace("$", "")
    for source, target in LATEX_REPLACEMENTS.items():
        value = value.replace(source, target)
    value = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", value)
    value = re.sub(r"\^\{([^{}]+)\}", lambda match: match.group(1).translate(SUPERSCRIPT), value)
    value = re.sub(r"_\{([^{}]+)\}", lambda match: match.group(1).translate(SUBSCRIPT), value)
    value = re.sub(r"\^([0-9n])", lambda match: match.group(1).translate(SUPERSCRIPT), value)
    value = re.sub(r"_([0-9tni])", lambda match: match.group(1).translate(SUBSCRIPT), value)
    value = value.replace("\\,", " ").replace("\\ ", " ")
    return value


def _write_equation_assets(slide: SlideSpec, equations_dir: Path) -> list[Path]:
    equations_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[Path] = []
    for index, equation in enumerate(slide.equations, start=1):
        latex = str(equation.get("latex", "")).strip()
        stem = f"{slide.id}_equation_{index:02d}"
        tex_path = equations_dir / f"{stem}.tex"
        svg_path = equations_dir / f"{stem}.svg"
        tex_path.write_text(
            "\\documentclass[preview]{standalone}\n\\usepackage{amsmath}\n\\begin{document}\n"
            f"\\[{latex}\\]\n\\end{{document}}\n", encoding="utf-8"
        )
        label = html.escape(latex_to_display(latex))
        svg_path.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="180" viewBox="0 0 1200 180">'
            '<rect width="1200" height="180" rx="20" fill="#FFFFFF"/>'
            f'<text x="600" y="108" text-anchor="middle" font-family="Cambria Math, serif" '
            f'font-size="48" fill="#17324D">{label}</text></svg>', encoding="utf-8"
        )
        outputs.extend([tex_path, svg_path])
    return outputs


def _notes(slide, slide_spec: SlideSpec, spec: PresentationSpec):
    lines = [slide_spec.notes.strip()] if slide_spec.notes.strip() else []
    if slide_spec.sources:
        lines.append("[Sources]")
        for source_id in slide_spec.sources:
            source = spec.sources[source_id]
            label = source.get("title", source_id)
            locator = source.get("url", source.get("citation", ""))
            lines.append(f"- {label}: {locator}".rstrip(": "))
    if lines:
        slide.notes_slide.notes_text_frame.text = "\n".join(lines)


def _render_title(slide, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, number: int):
    _set_background(slide, theme, theme.primary)
    accent = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(0.17), Inches(7.5))
    accent.fill.solid(); accent.fill.fore_color.rgb = _rgb(theme.accent); accent.line.fill.background()
    _text_box(slide, 0.92, 1.38, 10.9, 2.0, data.title, size=42, color="FFFFFF",
              font=theme.title_font, bold=True, valign=MSO_ANCHOR.MIDDLE)
    if data.subtitle:
        _text_box(slide, 0.96, 3.55, 9.7, 0.8, data.subtitle, size=23, color="DDE7F0", font=theme.body_font)
    _text_box(slide, 0.96, 6.38, 9.0, 0.38, f"Designed for {spec.audience}", size=14,
              color="B7C8D8", font=theme.body_font)


def _render_section(slide, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, number: int):
    _set_background(slide, theme, theme.accent)
    _text_box(slide, 0.84, 0.7, 1.2, 0.5, f"{number:02d}", size=18, color="FFFFFF", font=theme.body_font, bold=True)
    _text_box(slide, 0.84, 2.25, 11.2, 1.25, data.title, size=38, color="FFFFFF",
              font=theme.title_font, bold=True, valign=MSO_ANCHOR.MIDDLE)
    if data.subtitle:
        _text_box(slide, 0.88, 3.75, 10.4, 0.8, data.subtitle, size=22, color="FFF2E8", font=theme.body_font)


def _render_bullets(slide, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, number: int):
    _set_background(slide, theme); _add_header(slide, data.title, theme, number); _add_footer(slide, spec, theme)
    items = data.bullets or _paragraphs(data)
    _box(slide, 0.74, 1.38, 0.12, 4.9, theme.accent, radius=False)
    _add_bullets(slide, items, 1.12, 1.45, 10.9, 4.9, theme, size=21)


def _render_concept(slide, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, number: int):
    _set_background(slide, theme); _add_header(slide, data.title, theme, number); _add_footer(slide, spec, theme)
    paragraphs = _paragraphs(data)
    lead = paragraphs[0] if paragraphs else data.subtitle
    _text_box(slide, 0.78, 1.48, 7.45, 1.32, lead, size=25, color=theme.primary,
              font=theme.title_font, bold=True, valign=MSO_ANCHOR.MIDDLE)
    _box(slide, 8.58, 1.48, 3.85, 4.75, theme.primary)
    callout = data.subtitle or (paragraphs[1] if len(paragraphs) > 1 else "Connect the idea to the problem it solves.")
    _text_box(slide, 8.96, 2.02, 3.1, 3.2, callout, size=22, color="FFFFFF", font=theme.body_font,
              bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
    rest = paragraphs[1:] if len(paragraphs) > 1 else data.bullets
    if rest:
        _add_bullets(slide, rest[:4], 0.84, 3.15, 7.15, 2.7, theme, size=18)


def _column(slide, x, heading, body, theme: ThemeSpec, color):
    _box(slide, x, 1.48, 5.72, 4.95, theme.surface, line="D9E1E8")
    _box(slide, x, 1.48, 5.72, 0.72, color, radius=False)
    _text_box(slide, x + 0.25, 1.62, 5.15, 0.38, heading, size=20, color="FFFFFF",
              font=theme.title_font, bold=True, valign=MSO_ANCHOR.MIDDLE)
    if isinstance(body, list):
        _add_bullets(slide, [str(item) for item in body], x + 0.3, 2.5, 5.05, 3.5, theme, size=17)
    else:
        _text_box(slide, x + 0.3, 2.55, 5.05, 3.2, str(body), size=19, color=theme.text, font=theme.body_font)


def _render_two_column(slide, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, number: int):
    _set_background(slide, theme); _add_header(slide, data.title, theme, number); _add_footer(slide, spec, theme)
    columns = list(data.columns[:2])
    while len(columns) < 2:
        columns.append({"heading": "", "bullets": []})
    for x, column, color in zip((0.74, 6.86), columns, (theme.primary, theme.secondary)):
        body = column.get("bullets", column.get("text", ""))
        _column(slide, x, str(column.get("heading", "")), body, theme, color)


def _render_equation(slide, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, number: int):
    _set_background(slide, theme); _add_header(slide, data.title, theme, number); _add_footer(slide, spec, theme)
    _box(slide, 0.8, 1.55, 11.75, 1.55, theme.surface, line="D9E1E8")
    equation = latex_to_display(str(data.equations[0].get("latex", ""))) if data.equations else ""
    _text_box(slide, 1.08, 1.77, 11.15, 1.0, equation, size=28, color=theme.primary,
              font="Cambria Math", bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
    explanation = [str(item.get("text", "")) for item in data.content if isinstance(item, dict) and item.get("text")]
    _add_bullets(slide, explanation or data.bullets, 1.04, 3.5, 10.9, 2.5, theme, size=19)


def _render_comparison(slide, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, number: int):
    _render_two_column(slide, data, spec, theme, number)


def _render_chart(slide, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, number: int):
    _set_background(slide, theme); _add_header(slide, data.title, theme, number); _add_footer(slide, spec, theme)
    chart_spec = data.chart or {}
    categories = [str(x) for x in chart_spec.get("categories", [])]
    series = chart_spec.get("series", [])
    chart_data = ChartData(); chart_data.categories = categories
    for item in series:
        chart_data.add_series(str(item.get("name", "Series")), [float(x) for x in item.get("values", [])])
    chart_type = XL_CHART_TYPE.LINE_MARKERS if chart_spec.get("type") == "line" else XL_CHART_TYPE.COLUMN_CLUSTERED
    chart = slide.shapes.add_chart(chart_type, Inches(0.82), Inches(1.42), Inches(11.68), Inches(4.95), chart_data).chart
    chart.has_legend = len(series) > 1
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM
    chart.value_axis.has_major_gridlines = True
    chart.value_axis.tick_labels.font.name = theme.body_font; chart.value_axis.tick_labels.font.size = Pt(11)
    chart.category_axis.tick_labels.font.name = theme.body_font; chart.category_axis.tick_labels.font.size = Pt(11)
    palette = [theme.accent, theme.secondary, theme.primary]
    for index, series_object in enumerate(chart.series):
        series_object.format.fill.solid(); series_object.format.fill.fore_color.rgb = _rgb(palette[index % 3])


def _render_process(slide, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, number: int):
    _set_background(slide, theme); _add_header(slide, data.title, theme, number); _add_footer(slide, spec, theme)
    steps = data.steps[:5]; count = len(steps); box_w = min(2.18, (11.7 - 0.35 * (count - 1)) / count)
    total = box_w * count + 0.35 * (count - 1); start = (13.333 - total) / 2
    centers = [(start + i * (box_w + 0.35) + box_w / 2, 3.7) for i in range(count)]
    for left, right in zip(centers, centers[1:]):
        connector = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(left[0]), Inches(left[1]), Inches(right[0]), Inches(right[1]))
        connector.line.color.rgb = _rgb(theme.muted); connector.line.width = Pt(2)
    for index, (label, center) in enumerate(zip(steps, centers), 1):
        x = center[0] - box_w / 2
        _box(slide, x, 2.65, box_w, 2.05, theme.surface, line="D9E1E8")
        _text_box(slide, x + 0.15, 2.87, box_w - 0.3, 0.35, f"{index:02d}", size=14,
                  color=theme.accent, font=theme.body_font, bold=True, align=PP_ALIGN.CENTER)
        _text_box(slide, x + 0.15, 3.35, box_w - 0.3, 0.92, label, size=16, color=theme.primary,
                  font=theme.body_font, bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)


def _render_worked_example(slide, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, number: int):
    _set_background(slide, theme); _add_header(slide, data.title, theme, number); _add_footer(slide, spec, theme)
    _box(slide, 0.78, 1.4, 11.8, 0.9, theme.primary)
    _text_box(slide, 1.02, 1.59, 11.25, 0.48, data.problem, size=18, color="FFFFFF", font=theme.body_font,
              bold=True, valign=MSO_ANCHOR.MIDDLE)
    _add_bullets(slide, data.steps, 1.0, 2.65, 7.4, 3.45, theme, size=17)
    _box(slide, 8.76, 2.66, 3.55, 3.0, "E6F4F1", line=theme.secondary)
    _text_box(slide, 9.05, 2.95, 2.95, 0.38, "Answer", size=18, color=theme.secondary,
              font=theme.title_font, bold=True, align=PP_ALIGN.CENTER)
    _text_box(slide, 9.05, 3.5, 2.95, 1.55, data.answer, size=21, color=theme.primary,
              font="Cambria Math", bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)


def _render_exercise(slide, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, number: int):
    _set_background(slide, theme, theme.primary); _text_box(slide, 0.84, 0.55, 1.2, 0.4, "APPLY", size=13,
        color=theme.accent, font=theme.body_font, bold=True)
    _text_box(slide, 0.84, 1.35, 11.4, 0.8, data.title, size=34, color="FFFFFF", font=theme.title_font, bold=True)
    _box(slide, 0.84, 2.5, 11.45, 2.5, "FFFFFF")
    _text_box(slide, 1.2, 2.85, 10.75, 1.8, data.prompt or data.subtitle, size=24, color=theme.primary,
              font=theme.body_font, bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
    if data.bullets:
        _text_box(slide, 1.0, 5.55, 11.1, 0.7, "  •  ".join(data.bullets), size=15, color="DDE7F0",
                  font=theme.body_font, align=PP_ALIGN.CENTER)


def _render_summary(slide, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, number: int):
    _set_background(slide, theme); _add_header(slide, data.title, theme, number); _add_footer(slide, spec, theme)
    items = data.bullets or _paragraphs(data)
    y = 1.55
    for index, item in enumerate(items[:4], 1):
        _text_box(slide, 0.92, y, 0.5, 0.55, str(index), size=22, color=theme.accent,
                  font=theme.title_font, bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
        _text_box(slide, 1.62, y, 10.45, 0.62, item, size=21, color=theme.primary,
                  font=theme.body_font, bold=True, valign=MSO_ANCHOR.MIDDLE)
        y += 1.18


def render_presentation(spec: PresentationSpec, output_path: str | Path, equations_dir: str | Path) -> CompileResult:
    output_path, equations_dir = Path(output_path), Path(equations_dir)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    presentation = Presentation()
    if spec.theme.aspect_ratio == "16:9":
        presentation.slide_width, presentation.slide_height = Inches(13.333), Inches(7.5)
    else:
        presentation.slide_width, presentation.slide_height = Inches(10), Inches(7.5)
    blank = presentation.slide_layouts[6]
    renderers = {
        "title": _render_title, "section": _render_section, "concept": _render_concept,
        "bullets": _render_bullets, "two_column": _render_two_column,
        "equation_explanation": _render_equation, "comparison": _render_comparison,
        "chart": _render_chart, "process": _render_process, "worked_example": _render_worked_example,
        "exercise": _render_exercise, "summary": _render_summary,
    }
    equation_files: list[Path] = []
    for number, slide_spec in enumerate(spec.slides, 1):
        slide = presentation.slides.add_slide(blank)
        renderers[slide_spec.type](slide, slide_spec, spec, spec.theme, number)
        _notes(slide, slide_spec, spec)
        if slide_spec.equations:
            equation_files.extend(_write_equation_assets(slide_spec, equations_dir))
    issues = validate_content(spec) + validate_geometry(presentation)
    errors = [issue for issue in issues if issue.severity == "error"]
    if errors:
        raise ValueError("Compilation stopped by validation errors: " + "; ".join(x.message for x in errors))
    presentation.save(output_path)
    return CompileResult(output_path, issues, equation_files)


def write_validation_report(path: str | Path, result: CompileResult) -> None:
    Path(path).write_text(json.dumps({"issues": [item.to_dict() for item in result.issues]}, indent=2), encoding="utf-8")
