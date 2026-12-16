from __future__ import annotations

import base64
import hashlib
import html
import io
import json
import os
import re
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image as PILImage
from pptx import Presentation
from pptx.chart.data import ChartData, XyChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.dml import MSO_THEME_COLOR
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls, qn
from pptx.util import Inches, Pt

from compiler import __version__ as LECTUREFORGE_VERSION
from .errors import ValidationIssue, json_pointer
from .fit import check_theme_contrast, choose_text_color, fit_title_font_size
from .limits import (
    LANGUAGE_FONT_MAP,
    LANGUAGE_LOCALE_MAP,
    RENDERER_PROFILE,
    SLIDE_DIMENSIONS,
    SUPPORTED_RENDERER_PROFILES,
    WCAG_LARGE_TEXT_MIN_RATIO,
    WCAG_NORMAL_TEXT_MIN_RATIO,
)
from .models import PresentationSpec, SlideSpec, ThemeSpec
from .omml import latex_to_omml, omml_paragraph_xml
from .validation import (
    LATEX_REPLACEMENTS,
    SUBSCRIPT,
    SUPERSCRIPT,
    convert_latex,
    find_unsupported_latex_commands,
    latex_to_display,
    validate_content,
    validate_geometry,
)

DEFAULT_TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "default_template.pptx"
_DEFAULT_THEME = ThemeSpec()


@dataclass(frozen=True)
class CompileResult:
    pptx_path: Path
    issues: list[ValidationIssue]
    equation_files: list[Path]


@dataclass(frozen=True)
class LayoutGrid:
    """Fractional slide layout coordinate helper supporting 16:9 and 4:3."""

    width: float
    height: float

    def x(self, frac: float) -> float:
        return frac * self.width

    def y(self, frac: float) -> float:
        return frac * self.height

    def w(self, frac: float) -> float:
        return frac * self.width

    def h(self, frac: float) -> float:
        return frac * self.height


@dataclass(frozen=True)
class _RenderContext:
    lang: str
    title_font: str
    body_font: str
    profile: str
    use_theme_fonts: bool


def resolve_language_locale(language: str) -> str:
    """Resolve presentation.language to a BCP-47 locale tag for OOXML lang attributes."""
    raw = (language or "English").strip()
    if not raw:
        return "en-US"
    lowered = raw.lower()
    if lowered in LANGUAGE_LOCALE_MAP:
        return LANGUAGE_LOCALE_MAP[lowered]
    if re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", raw):
        return raw
    return "en-US"


def _resolve_render_context(spec: PresentationSpec, profile: str) -> _RenderContext:
    locale = resolve_language_locale(spec.language)
    title_font = spec.theme.title_font
    body_font = spec.theme.body_font
    use_theme_fonts = profile == "template_v2" and title_font == "Aptos Display" and body_font == "Aptos"
    if locale in LANGUAGE_FONT_MAP:
        fallback_title, fallback_body = LANGUAGE_FONT_MAP[locale]
        if title_font == "Aptos Display":
            title_font = fallback_title
            use_theme_fonts = False
        if body_font == "Aptos":
            body_font = fallback_body
            use_theme_fonts = False
    if use_theme_fonts:
        title_font = "+mj-lt"
        body_font = "+mn-lt"
    return _RenderContext(
        lang=locale,
        title_font=title_font,
        body_font=body_font,
        profile=profile,
        use_theme_fonts=use_theme_fonts,
    )


def _rgb(value: str) -> RGBColor:
    return RGBColor.from_string(value)


def _apply_font_color(font_obj, hex_color: str, theme: ThemeSpec, profile: str) -> None:
    """Use MSO_THEME_COLOR in template_v2 when color matches default theme slots, else RGBColor."""
    cleaned = hex_color.strip().lstrip("#").upper()
    if profile == "template_v2":
        if cleaned == _DEFAULT_THEME.primary and theme.primary == _DEFAULT_THEME.primary:
            font_obj.color.theme_color = MSO_THEME_COLOR.DARK_2
            return
        if cleaned == _DEFAULT_THEME.text and theme.text == _DEFAULT_THEME.text:
            font_obj.color.theme_color = MSO_THEME_COLOR.DARK_1
            return
        if cleaned == "FFFFFF":
            font_obj.color.theme_color = MSO_THEME_COLOR.LIGHT_2
            return
        if cleaned == _DEFAULT_THEME.accent and theme.accent == _DEFAULT_THEME.accent:
            font_obj.color.theme_color = MSO_THEME_COLOR.ACCENT_1
            return
        if cleaned == _DEFAULT_THEME.secondary and theme.secondary == _DEFAULT_THEME.secondary:
            font_obj.color.theme_color = MSO_THEME_COLOR.ACCENT_2
            return
    font_obj.color.rgb = _rgb(cleaned)


def _c_nv_pr(shape):
    nodes = shape._element.xpath(
        "./*[local-name()='nvSpPr' or local-name()='nvGraphicFramePr' or local-name()='nvPicPr' or local-name()='nvCxnSpPr']/*[local-name()='cNvPr']"
    )
    return nodes[0] if nodes else None


def _set_shape_meta(shape, *, name: str | None = None, descr: str | None = None, decorative: bool = False) -> None:
    """Set OOXML shape name, alt text (descr), and optional Office decorative marker."""
    c_nv_pr = _c_nv_pr(shape)
    if c_nv_pr is None:
        return
    if name is not None:
        c_nv_pr.set("name", name)
    if descr is not None:
        c_nv_pr.set("descr", descr)
    if decorative:
        c_nv_pr.set("descr", "")
        ext_lst = c_nv_pr.find(qn("a:extLst"))
        if ext_lst is None:
            ext_lst = parse_xml(f"<a:extLst {nsdecls('a')}/>")
            c_nv_pr.append(ext_lst)
        ext = parse_xml(
            '<a:ext xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'uri="{C183D7F6-B498-43B3-948B-1728B52AA6E4}">'
            '<adec:decorative xmlns:adec="http://schemas.microsoft.com/office/drawing/2017/decorative" val="1"/>'
            "</a:ext>"
        )
        ext_lst.append(ext)


def _set_alt_text(shape, descr: str, *, name: str | None = None) -> None:
    _set_shape_meta(shape, name=name, descr=descr)


def _set_run_lang(run, lang: str) -> None:
    r_pr = run._r.get_or_add_rPr()
    r_pr.set("lang", lang)


def _remove_unused_placeholders(slide, keep_indices: set[int]) -> None:
    """Remove unused template placeholders so no empty boxes or 4:3 geometry issues remain."""
    for ph in list(slide.placeholders):
        if ph.placeholder_format.idx not in keep_indices:
            sp = ph._element
            parent = sp.getparent()
            if parent is not None:
                parent.remove(sp)


def _populate_title_shape(
    slide,
    grid: LayoutGrid,
    fx: float,
    fy: float,
    fw: float,
    fh: float,
    text: str,
    *,
    size: int,
    color: str,
    theme: ThemeSpec,
    ctx: _RenderContext,
    slide_id: str,
    valign=MSO_ANCHOR.MIDDLE,
    align=PP_ALIGN.LEFT,
):
    """Populate real title placeholder in template_v2, or create title textbox in v1 profiles."""
    if ctx.profile == "template_v2" and slide.shapes.title is not None:
        shape = slide.shapes.title
        shape.left = Inches(grid.x(fx))
        shape.top = Inches(grid.y(fy))
        shape.width = Inches(grid.w(fw))
        shape.height = Inches(grid.h(fh))
        frame = shape.text_frame
        frame.clear()
        frame.margin_left = frame.margin_right = Inches(0.04)
        frame.margin_top = frame.margin_bottom = Inches(0.04)
        frame.vertical_anchor = valign
        frame.word_wrap = True
        paragraph = frame.paragraphs[0]
        paragraph.alignment = align
        run = paragraph.add_run()
        run.text = text
        run.font.name = ctx.title_font
        run.font.size = Pt(size)
        run.font.bold = True
        _apply_font_color(run.font, color, theme, ctx.profile)
        _set_run_lang(run, ctx.lang)
        _set_shape_meta(shape, name=f"lf:{slide_id}:title")
        return shape

    return _text_box(
        slide,
        grid,
        fx,
        fy,
        fw,
        fh,
        text,
        size=size,
        color=color,
        font=ctx.title_font,
        bold=True,
        align=align,
        valign=valign,
        lang=ctx.lang,
        name=f"lf:{slide_id}:title",
        theme=theme,
        profile=ctx.profile,
    )


def _text_box(
    slide,
    grid: LayoutGrid,
    fx: float,
    fy: float,
    fw: float,
    fh: float,
    text: str = "",
    *,
    size: int = 20,
    color: str = "17212B",
    font: str = "Aptos",
    bold: bool = False,
    align=PP_ALIGN.LEFT,
    valign=MSO_ANCHOR.TOP,
    margin: float = 0.04,
    lang: str = "en-US",
    name: str | None = None,
    descr: str | None = None,
    theme: ThemeSpec | None = None,
    profile: str = "structured_v1",
):
    shape = slide.shapes.add_textbox(
        Inches(grid.x(fx)),
        Inches(grid.y(fy)),
        Inches(grid.w(fw)),
        Inches(grid.h(fh)),
    )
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
    if theme is not None:
        _apply_font_color(run.font, color, theme, profile)
    else:
        run.font.color.rgb = _rgb(color)
    _set_run_lang(run, lang)
    if name or descr is not None:
        _set_shape_meta(shape, name=name, descr=descr)
    return shape


def _field_box(
    slide,
    grid: LayoutGrid,
    fx: float,
    fy: float,
    fw: float,
    fh: float,
    field_type: str,
    display_text: str,
    *,
    slide_id: str,
    size: int = 12,
    color: str = "55606C",
    font: str = "Aptos",
    align=PP_ALIGN.LEFT,
    lang: str = "en-US",
    name: str | None = None,
):
    """Add an OOXML field (<a:fld type="slidenum"|"ftr">) with deterministic field GUID."""
    shape = slide.shapes.add_textbox(
        Inches(grid.x(fx)),
        Inches(grid.y(fy)),
        Inches(grid.w(fw)),
        Inches(grid.h(fh)),
    )
    frame = shape.text_frame
    frame.clear()
    frame.margin_left = frame.margin_right = Inches(0.02)
    frame.margin_top = frame.margin_bottom = Inches(0.02)
    frame.word_wrap = True
    paragraph = frame.paragraphs[0]
    paragraph.alignment = align

    fld_guid = "{" + str(uuid.uuid5(uuid.NAMESPACE_DNS, f"lectureforge:{slide_id}:{field_type}")).upper() + "}"
    sz_hundredths = int(size * 100)
    fld_xml = (
        f'<a:fld {nsdecls("a")} id="{fld_guid}" type="{html.escape(field_type)}">'
        f'<a:rPr lang="{html.escape(lang)}" sz="{sz_hundredths}" dirty="0">'
        f'<a:solidFill><a:srgbClr val="{html.escape(color)}"/></a:solidFill>'
        f'<a:latin typeface="{html.escape(font)}"/>'
        f"</a:rPr>"
        f"<a:t>{html.escape(display_text)}</a:t>"
        f"</a:fld>"
    )
    paragraph._p.append(parse_xml(fld_xml))
    if name:
        _set_shape_meta(shape, name=name)
    return shape


def _box(
    slide,
    grid: LayoutGrid,
    fx: float,
    fy: float,
    fw: float,
    fh: float,
    fill: str,
    *,
    radius: bool = True,
    line: str | None = None,
    name: str | None = None,
    decorative: bool = True,
    descr: str | None = None,
):
    kind = MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE
    shape = slide.shapes.add_shape(
        kind,
        Inches(grid.x(fx)),
        Inches(grid.y(fy)),
        Inches(grid.w(fw)),
        Inches(grid.h(fh)),
    )
    shape.fill.solid()
    shape.fill.fore_color.rgb = _rgb(fill)
    shape.line.color.rgb = _rgb(line or fill)
    _set_shape_meta(shape, name=name, descr=descr, decorative=decorative and descr is None)
    return shape


def _set_background(slide, theme: ThemeSpec, color: str | None = None, *, profile: str = "structured_v1") -> None:
    cleaned = (color or theme.background).strip().lstrip("#").upper()
    slide.background.fill.solid()
    if profile == "template_v2" and color is None and cleaned == _DEFAULT_THEME.background:
        slide.background.fill.fore_color.theme_color = MSO_THEME_COLOR.LIGHT_1
    elif profile == "template_v2" and cleaned == _DEFAULT_THEME.primary and theme.primary == _DEFAULT_THEME.primary:
        slide.background.fill.fore_color.theme_color = MSO_THEME_COLOR.DARK_2
    elif profile == "template_v2" and cleaned == _DEFAULT_THEME.accent and theme.accent == _DEFAULT_THEME.accent:
        slide.background.fill.fore_color.theme_color = MSO_THEME_COLOR.ACCENT_1
    else:
        slide.background.fill.fore_color.rgb = _rgb(cleaned)


def _add_header(
    slide,
    grid: LayoutGrid,
    title: str,
    slide_id: str,
    theme: ThemeSpec,
    ctx: _RenderContext,
    number: int,
) -> None:
    title_w = grid.w(0.840)
    title_h = grid.h(0.100)
    title_pt = fit_title_font_size(title, title_w, title_h, base_pt=30, min_pt=18)
    title_color = choose_text_color(theme.background, preferred=theme.primary, min_ratio=WCAG_LARGE_TEXT_MIN_RATIO)
    _populate_title_shape(
        slide,
        grid,
        0.054,
        0.038,
        0.840,
        0.100,
        title,
        size=title_pt,
        color=title_color,
        theme=theme,
        ctx=ctx,
        slide_id=slide_id,
    )
    rule = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE,
        Inches(grid.x(0.056)),
        Inches(grid.y(0.145)),
        Inches(grid.w(0.056)),
        Inches(grid.h(0.0073)),
    )
    rule.fill.solid()
    rule.fill.fore_color.rgb = _rgb(theme.accent)
    rule.line.fill.background()
    _set_shape_meta(rule, name=f"lf:{slide_id}:decorative_rule", decorative=True)

    num_color = choose_text_color(theme.background, preferred=theme.muted, min_ratio=WCAG_NORMAL_TEXT_MIN_RATIO)
    _field_box(
        slide,
        grid,
        0.911,
        0.057,
        0.045,
        0.047,
        "slidenum",
        f"{number:02d}",
        slide_id=slide_id,
        size=12,
        color=num_color,
        font=ctx.body_font,
        align=PP_ALIGN.RIGHT,
        lang=ctx.lang,
        name=f"lf:{slide_id}:slidenum",
    )


def _format_slide_citations(data: SlideSpec, spec: PresentationSpec) -> str:
    if not data.sources:
        return ""
    parts: list[str] = []
    for src_id in data.sources:
        src = spec.sources.get(src_id, {})
        title = str(src.get("title", src_id)).strip()
        citation = str(src.get("citation", "")).strip()
        if citation:
            first_segment = citation.split(",")[0].strip()
            parts.append(f"{title} ({first_segment})" if first_segment and first_segment not in title else title)
        else:
            parts.append(title)
    text = "Sources: " + "; ".join(parts)
    return text[:120] + "…" if len(text) > 121 else text


def _add_footer(
    slide,
    grid: LayoutGrid,
    data: SlideSpec,
    spec: PresentationSpec,
    theme: ThemeSpec,
    ctx: _RenderContext,
) -> None:
    footer_color = choose_text_color(theme.background, preferred=theme.muted, min_ratio=WCAG_NORMAL_TEXT_MIN_RATIO)
    _field_box(
        slide,
        grid,
        0.056,
        0.946,
        0.440,
        0.032,
        "ftr",
        spec.title,
        slide_id=data.id,
        size=9,
        color=footer_color,
        font=ctx.body_font,
        align=PP_ALIGN.LEFT,
        lang=ctx.lang,
        name=f"lf:{data.id}:footer",
    )
    citations = _format_slide_citations(data, spec)
    if citations:
        _text_box(
            slide,
            grid,
            0.505,
            0.946,
            0.445,
            0.032,
            citations,
            size=9,
            color=footer_color,
            font=ctx.body_font,
            align=PP_ALIGN.RIGHT,
            margin=0.01,
            lang=ctx.lang,
            name=f"lf:{data.id}:citations",
        )


def _add_bullets(
    slide,
    grid: LayoutGrid,
    items: list[str],
    fx: float,
    fy: float,
    fw: float,
    fh: float,
    theme: ThemeSpec,
    ctx: _RenderContext,
    *,
    size: int = 20,
    accent: str | None = None,
    name: str | None = None,
    placeholder_shape=None,
):
    """Draw a real OOXML bullet list (<a:buChar char="•"/>) with proper language tags."""
    if placeholder_shape is not None:
        shape = placeholder_shape
        shape.left = Inches(grid.x(fx))
        shape.top = Inches(grid.y(fy))
        shape.width = Inches(grid.w(fw))
        shape.height = Inches(grid.h(fh))
    else:
        shape = slide.shapes.add_textbox(
            Inches(grid.x(fx)),
            Inches(grid.y(fy)),
            Inches(grid.w(fw)),
            Inches(grid.h(fh)),
        )
    frame = shape.text_frame
    frame.clear()
    frame.word_wrap = True
    frame.margin_left = Inches(0.05)
    frame.margin_right = Inches(0.03)
    frame.margin_top = Inches(0.03)
    frame.margin_bottom = Inches(0.03)
    text_color = accent or theme.text
    for index, item in enumerate(items):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.level = 0
        paragraph.space_after = Pt(12)
        paragraph.line_spacing = 1.08

        p_pr = paragraph._p.get_or_add_pPr()
        p_pr.set("marL", "228600")
        p_pr.set("indent", "-171450")
        for tag in ("a:buNone", "a:buChar", "a:buAutoNum"):
            existing = p_pr.find(qn(tag))
            if existing is not None:
                p_pr.remove(existing)
        p_pr.append(parse_xml(f'<a:buChar {nsdecls("a")} char="•"/>'))

        run = paragraph.add_run()
        run.text = str(item)
        run.font.name = ctx.body_font
        run.font.size = Pt(size)
        _apply_font_color(run.font, text_color, theme, ctx.profile)
        _set_run_lang(run, ctx.lang)
    if name:
        _set_shape_meta(shape, name=name)
    return frame


def _add_embedded_picture(
    slide,
    grid: LayoutGrid,
    image_spec: dict[str, Any],
    fx: float,
    fy: float,
    fw: float,
    fh: float,
    *,
    name: str,
) -> None:
    """Embed base64 image scaled proportionally within (fx, fy, fw, fh) with alt text."""
    raw_bytes = base64.b64decode(str(image_spec["data_base64"]).strip())
    max_w = grid.w(fw)
    max_h = grid.h(fh)
    try:
        with PILImage.open(io.BytesIO(raw_bytes)) as img:
            iw, ih = img.size
    except Exception:
        iw, ih = 1600, 900
    aspect = max(0.05, iw / max(1, ih))
    box_aspect = max_w / max(0.05, max_h)
    if aspect >= box_aspect:
        draw_w = max_w
        draw_h = max_w / aspect
    else:
        draw_h = max_h
        draw_w = max_h * aspect
    left = grid.x(fx) + (max_w - draw_w) / 2.0
    top = grid.y(fy) + (max_h - draw_h) / 2.0
    pic = slide.shapes.add_picture(io.BytesIO(raw_bytes), Inches(left), Inches(top), width=Inches(draw_w), height=Inches(draw_h))
    _set_alt_text(pic, str(image_spec["alt_text"]), name=name)


def _paragraphs(slide: SlideSpec) -> list[str]:
    values: list[str] = []
    for item in slide.content:
        if isinstance(item, dict) and item.get("text"):
            values.append(str(item["text"]))
        elif isinstance(item, str):
            values.append(item)
    return values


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
            f"\\[{latex}\\]\n\\end{{document}}\n",
            encoding="utf-8",
        )
        omml_res = latex_to_omml(latex)
        label = html.escape(omml_res.display_text if omml_res.is_native else latex)
        font_family = "Cambria Math, serif" if omml_res.is_native else "Consolas, monospace"
        font_size = "44" if omml_res.is_native else "32"
        svg_path.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="180" viewBox="0 0 1200 180">'
            '<rect width="1200" height="180" rx="20" fill="#FFFFFF"/>'
            f'<text x="600" y="108" text-anchor="middle" font-family="{font_family}" '
            f'font-size="{font_size}" fill="#17324D">{label}</text></svg>',
            encoding="utf-8",
        )
        outputs.extend([tex_path, svg_path])
    return outputs


def _notes(slide, slide_spec: SlideSpec, spec: PresentationSpec) -> None:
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


def _render_title(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, theme.primary, profile=ctx.profile)
    title_color = choose_text_color(theme.primary, preferred="FFFFFF", min_ratio=WCAG_LARGE_TEXT_MIN_RATIO)
    sub_color = choose_text_color(theme.primary, preferred="DDE7F0", min_ratio=WCAG_NORMAL_TEXT_MIN_RATIO)
    aud_color = choose_text_color(theme.primary, preferred="B7C8D8", min_ratio=WCAG_NORMAL_TEXT_MIN_RATIO)
    title_pt = fit_title_font_size(data.title, grid.w(0.818), grid.h(0.267), base_pt=42, min_pt=24)

    _populate_title_shape(slide, grid, 0.069, 0.184, 0.818, 0.267, data.title, size=title_pt, color=title_color, theme=theme, ctx=ctx, slide_id=data.id)
    accent = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), Inches(grid.w(0.013)), Inches(grid.h(1.0)))
    accent.fill.solid()
    accent.fill.fore_color.rgb = _rgb(theme.accent)
    accent.line.fill.background()
    _set_shape_meta(accent, name=f"lf:{data.id}:decorative_accent", decorative=True)

    if data.subtitle:
        _text_box(slide, grid, 0.072, 0.473, 0.728, 0.140, data.subtitle, size=23, color=sub_color, font=ctx.body_font, lang=ctx.lang, name=f"lf:{data.id}:subtitle", theme=theme, profile=ctx.profile)
    _text_box(slide, grid, 0.072, 0.851, 0.675, 0.051, f"Designed for {spec.audience}", size=14, color=aud_color, font=ctx.body_font, lang=ctx.lang, name=f"lf:{data.id}:audience", theme=theme, profile=ctx.profile)


def _render_section(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, theme.accent, profile=ctx.profile)
    title_color = choose_text_color(theme.accent, preferred="FFFFFF", min_ratio=WCAG_LARGE_TEXT_MIN_RATIO)
    body_color = choose_text_color(theme.accent, preferred="FFFFFF", min_ratio=WCAG_NORMAL_TEXT_MIN_RATIO)
    title_pt = fit_title_font_size(data.title, grid.w(0.840), grid.h(0.200), base_pt=38, min_pt=24)

    _populate_title_shape(slide, grid, 0.063, 0.280, 0.840, 0.200, data.title, size=title_pt, color=title_color, theme=theme, ctx=ctx, slide_id=data.id)
    _field_box(slide, grid, 0.063, 0.093, 0.090, 0.067, "slidenum", f"{number:02d}", slide_id=data.id, size=18, color=body_color, font=ctx.body_font, align=PP_ALIGN.LEFT, lang=ctx.lang, name=f"lf:{data.id}:slidenum")
    if data.subtitle:
        _text_box(slide, grid, 0.066, 0.500, 0.780, 0.140, data.subtitle, size=22, color=body_color, font=ctx.body_font, lang=ctx.lang, name=f"lf:{data.id}:subtitle", theme=theme, profile=ctx.profile)


def _render_bullets(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    body_ph = None
    if ctx.profile == "template_v2" and not data.image:
        for ph in slide.placeholders:
            if ph.placeholder_format.idx == 1:
                body_ph = ph
                break
        _remove_unused_placeholders(slide, {0, 1} if body_ph is not None else {0})
    else:
        _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, profile=ctx.profile)
    _add_header(slide, grid, data.title, data.id, theme, ctx, number)
    items = data.bullets or _paragraphs(data)
    _box(slide, grid, 0.056, 0.184, 0.009, 0.653, theme.accent, radius=False, name=f"lf:{data.id}:decorative_bar")
    bullets_fw = 0.460 if data.image else 0.818
    _add_bullets(slide, grid, items, 0.084, 0.193, bullets_fw, 0.653, theme, ctx, size=21, name=f"lf:{data.id}:bullets", placeholder_shape=body_ph)
    if data.image:
        _add_embedded_picture(slide, grid, data.image, 0.560, 0.193, 0.380, 0.620, name=f"lf:{data.id}:image")
    _add_footer(slide, grid, data, spec, theme, ctx)


def _render_concept(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, profile=ctx.profile)
    _add_header(slide, grid, data.title, data.id, theme, ctx, number)
    paragraphs = _paragraphs(data)
    lead = paragraphs[0] if paragraphs else data.subtitle
    lead_color = choose_text_color(theme.background, preferred=theme.primary, min_ratio=WCAG_LARGE_TEXT_MIN_RATIO)
    _text_box(slide, grid, 0.059, 0.197, 0.559, 0.235, lead, size=21, color=lead_color, font=ctx.title_font, bold=True, valign=MSO_ANCHOR.MIDDLE, lang=ctx.lang, name=f"lf:{data.id}:lead", theme=theme, profile=ctx.profile)
    _box(slide, grid, 0.644, 0.197, 0.289, 0.633, theme.primary, name=f"lf:{data.id}:decorative_callout_bg")
    callout = data.subtitle or (paragraphs[1] if len(paragraphs) > 1 else "Connect the idea to the problem it solves.")
    callout_color = choose_text_color(theme.primary, preferred="FFFFFF", min_ratio=WCAG_NORMAL_TEXT_MIN_RATIO)
    _text_box(slide, grid, 0.672, 0.269, 0.233, 0.427, callout, size=20, color=callout_color, font=ctx.body_font, bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE, lang=ctx.lang, name=f"lf:{data.id}:callout", theme=theme, profile=ctx.profile)
    rest = paragraphs[1:] if len(paragraphs) > 1 else data.bullets
    if rest:
        _add_bullets(slide, grid, rest[:4], 0.063, 0.445, 0.536, 0.420, theme, ctx, size=18, name=f"lf:{data.id}:bullets")
    _add_footer(slide, grid, data, spec, theme, ctx)


def _column(slide, grid: LayoutGrid, fx: float, heading: str, body, theme: ThemeSpec, ctx: _RenderContext, color: str, slide_id: str, col_num: int) -> None:
    col_w = 0.429
    _box(slide, grid, fx, 0.197, col_w, 0.660, theme.surface, line="D9E1E8", name=f"lf:{slide_id}:decorative_col{col_num}_card")
    _box(slide, grid, fx, 0.197, col_w, 0.096, color, radius=False, name=f"lf:{slide_id}:decorative_col{col_num}_hdr")
    hdr_text_color = choose_text_color(color, preferred="FFFFFF", min_ratio=WCAG_NORMAL_TEXT_MIN_RATIO)
    _text_box(slide, grid, fx + 0.019, 0.216, col_w - 0.043, 0.065, heading, size=20, color=hdr_text_color, font=ctx.title_font, bold=True, valign=MSO_ANCHOR.MIDDLE, lang=ctx.lang, name=f"lf:{slide_id}:col{col_num}_heading", theme=theme, profile=ctx.profile)
    if isinstance(body, list):
        _add_bullets(slide, grid, [str(item) for item in body], fx + 0.023, 0.333, col_w - 0.050, 0.467, theme, ctx, size=17, name=f"lf:{slide_id}:col{col_num}_bullets")
    else:
        _text_box(slide, grid, fx + 0.023, 0.340, col_w - 0.050, 0.427, str(body), size=19, color=theme.text, font=ctx.body_font, lang=ctx.lang, name=f"lf:{slide_id}:col{col_num}_text", theme=theme, profile=ctx.profile)


def _render_two_column(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, profile=ctx.profile)
    _add_header(slide, grid, data.title, data.id, theme, ctx, number)
    columns = list(data.columns[:2])
    while len(columns) < 2:
        columns.append({"heading": "", "bullets": []})
    for col_num, (fx, column, color) in enumerate(zip((0.056, 0.515), columns, (theme.primary, theme.secondary)), start=1):
        body = column.get("bullets", column.get("text", ""))
        _column(slide, grid, fx, str(column.get("heading", "")), body, theme, ctx, color, data.id, col_num)
    _add_footer(slide, grid, data, spec, theme, ctx)


def _render_equation(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, profile=ctx.profile)
    _add_header(slide, grid, data.title, data.id, theme, ctx, number)
    raw_latex = str(data.equations[0].get("latex", "")).strip() if data.equations else ""
    omml_res = latex_to_omml(raw_latex)

    if omml_res.is_native and omml_res.omml_xml:
        _box(slide, grid, 0.060, 0.207, 0.881, 0.207, theme.surface, line="D9E1E8", name=f"lf:{data.id}:equation_box", decorative=False, descr=f"Equation container (LaTeX): {raw_latex}")
        eq_shape = slide.shapes.add_textbox(Inches(grid.x(0.081)), Inches(grid.y(0.236)), Inches(grid.w(0.836)), Inches(grid.h(0.145)))
        frame = eq_shape.text_frame
        frame.clear()
        frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        frame.word_wrap = True
        paragraph = frame.paragraphs[0]
        paragraph.alignment = PP_ALIGN.CENTER
        paragraph._p.append(parse_xml(omml_paragraph_xml(omml_res.omml_xml)))
        _set_alt_text(eq_shape, f"Equation (LaTeX): {raw_latex}", name=f"lf:{data.id}:equation")
    else:
        cmds = ", ".join(omml_res.unsupported_commands) or "unsupported syntax"
        issues.append(
            ValidationIssue(
                code="equation-fallback",
                severity="warning",
                slide_id=data.id,
                path=json_pointer("slides", number - 1, "equations", 0, "latex"),
                message=f"Unsupported LaTeX command(s): {cmds}. Equation rendered as plain LaTeX source in a styled box.",
                suggestion="Simplify the LaTeX expression to supported OMML commands or inspect the styled LaTeX source box.",
            )
        )
        _box(slide, grid, 0.060, 0.207, 0.881, 0.207, "F0F4F8", line=theme.accent, name=f"lf:{data.id}:equation_box", decorative=False, descr=f"Equation container (LaTeX): {raw_latex}")
        _text_box(slide, grid, 0.075, 0.213, 0.160, 0.032, "LaTeX source", size=10, color=theme.muted, font=ctx.body_font, bold=True, lang=ctx.lang, name=f"lf:{data.id}:equation_badge")
        eq_shape = _text_box(slide, grid, 0.081, 0.248, 0.836, 0.145, raw_latex, size=18, color=theme.primary, font="Consolas", bold=False, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE, lang=ctx.lang, name=f"lf:{data.id}:equation", descr=f"Equation (LaTeX): {raw_latex}")
        _set_alt_text(eq_shape, f"Equation (LaTeX): {raw_latex}", name=f"lf:{data.id}:equation")

    explanation = [str(item.get("text", "")) for item in data.content if isinstance(item, dict) and item.get("text")]
    _add_bullets(slide, grid, explanation or data.bullets, 0.078, 0.467, 0.818, 0.380, theme, ctx, size=19, name=f"lf:{data.id}:explanation")
    _add_footer(slide, grid, data, spec, theme, ctx)


def _render_comparison(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _render_two_column(slide, grid, data, spec, theme, ctx, number, issues)


_CHART_TYPE_MAP = {
    "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
    "line": XL_CHART_TYPE.LINE_MARKERS,
    "horizontal_bar": XL_CHART_TYPE.BAR_CLUSTERED,
    "stacked_bar": XL_CHART_TYPE.BAR_STACKED,
    "pie": XL_CHART_TYPE.PIE,
    "scatter": XL_CHART_TYPE.XY_SCATTER,
}


def _render_chart(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, profile=ctx.profile)
    _add_header(slide, grid, data.title, data.id, theme, ctx, number)
    chart_spec = data.chart or {}
    categories = chart_spec.get("categories", [])
    series = chart_spec.get("series", [])
    chart_kind = str(chart_spec.get("type", "column"))
    chart_type = _CHART_TYPE_MAP.get(chart_kind, XL_CHART_TYPE.COLUMN_CLUSTERED)
    series_names: list[str] = []

    if chart_kind == "scatter":
        xy_data = XyChartData()
        x_vals: list[float] = []
        for idx, cat in enumerate(categories):
            try:
                x_vals.append(float(cat))
            except (TypeError, ValueError):
                x_vals.append(float(idx))
        for item in series:
            s_name = str(item.get("name", "Series"))
            series_names.append(s_name)
            s_obj = xy_data.add_series(s_name)
            for xv, yv in zip(x_vals, item.get("values", [])):
                s_obj.add_data_point(xv, float(yv))
        chart_data_obj: Any = xy_data
    else:
        cat_data = ChartData()
        cat_data.categories = [str(x) for x in categories]
        for item in series:
            s_name = str(item.get("name", "Series"))
            series_names.append(s_name)
            cat_data.add_series(s_name, [float(x) for x in item.get("values", [])])
        chart_data_obj = cat_data

    chart_shape = slide.shapes.add_chart(
        chart_type,
        Inches(grid.x(0.062)),
        Inches(grid.y(0.189)),
        Inches(grid.w(0.876)),
        Inches(grid.h(0.660)),
        chart_data_obj,
    )
    alt_descr = (
        f"{chart_kind.replace('_', ' ').capitalize()} chart titled '{data.title}' showing "
        f"{', '.join(series_names) or 'data'} across {len(categories)} categories."
    )
    _set_alt_text(chart_shape, alt_descr, name=f"lf:{data.id}:chart")

    chart = chart_shape.chart
    chart.has_legend = len(series) > 1 or chart_kind == "pie"
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.BOTTOM

    if chart_kind != "pie":
        try:
            chart.value_axis.has_major_gridlines = True
            chart.value_axis.tick_labels.font.name = ctx.body_font
            chart.value_axis.tick_labels.font.size = Pt(11)
            chart.category_axis.tick_labels.font.name = ctx.body_font
            chart.category_axis.tick_labels.font.size = Pt(11)
            if chart_spec.get("number_format"):
                chart.value_axis.tick_labels.number_format = str(chart_spec["number_format"])
            if chart_spec.get("x_axis_title"):
                chart.category_axis.has_title = True
                chart.category_axis.axis_title.text_frame.text = str(chart_spec["x_axis_title"])
            if chart_spec.get("y_axis_title"):
                chart.value_axis.has_title = True
                chart.value_axis.axis_title.text_frame.text = str(chart_spec["y_axis_title"])
        except Exception:
            pass

    if chart_spec.get("data_labels"):
        try:
            plot = chart.plots[0]
            plot.has_data_labels = True
            if chart_spec.get("number_format"):
                plot.data_labels.number_format = str(chart_spec["number_format"])
        except Exception:
            pass

    palette = [theme.accent, theme.secondary, theme.primary]
    if chart_kind != "pie":
        for index, series_object in enumerate(chart.series):
            try:
                series_object.format.fill.solid()
                series_object.format.fill.fore_color.rgb = _rgb(palette[index % 3])
            except Exception:
                pass
    _add_footer(slide, grid, data, spec, theme, ctx)


def _render_process(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, profile=ctx.profile)
    _add_header(slide, grid, data.title, data.id, theme, ctx, number)
    steps = data.steps[:5]
    count = len(steps)
    gap_f = 0.026
    usable_f = 0.878
    box_wf = min(0.164, (usable_f - gap_f * (count - 1)) / count)
    total_f = box_wf * count + gap_f * (count - 1)
    start_f = (1.0 - total_f) / 2.0
    cy_f = 0.493
    centers = [(start_f + i * (box_wf + gap_f) + box_wf / 2.0, cy_f) for i in range(count)]
    for conn_idx, (left, right) in enumerate(zip(centers, centers[1:]), start=1):
        connector = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(grid.x(left[0])), Inches(grid.y(left[1])), Inches(grid.x(right[0])), Inches(grid.y(right[1])))
        connector.line.color.rgb = _rgb(theme.muted)
        connector.line.width = Pt(2)
        _set_shape_meta(connector, name=f"lf:{data.id}:decorative_conn_{conn_idx}", decorative=True)
    num_color = choose_text_color(theme.surface, preferred=theme.accent, min_ratio=WCAG_NORMAL_TEXT_MIN_RATIO)
    for index, (label, center) in enumerate(zip(steps, centers), 1):
        xf = center[0] - box_wf / 2.0
        _box(slide, grid, xf, 0.353, box_wf, 0.290, theme.surface, line="D9E1E8", name=f"lf:{data.id}:decorative_step_{index}")
        _text_box(slide, grid, xf + 0.011, 0.375, box_wf - 0.022, 0.047, f"{index:02d}", size=14, color=num_color, font=ctx.body_font, bold=True, align=PP_ALIGN.CENTER, lang=ctx.lang, name=f"lf:{data.id}:step_{index}_num", theme=theme, profile=ctx.profile)
        _text_box(slide, grid, xf + 0.011, 0.440, box_wf - 0.022, 0.160, label, size=16, color=theme.primary, font=ctx.body_font, bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE, lang=ctx.lang, name=f"lf:{data.id}:step_{index}", theme=theme, profile=ctx.profile)
    _add_footer(slide, grid, data, spec, theme, ctx)


def _render_worked_example(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, profile=ctx.profile)
    _add_header(slide, grid, data.title, data.id, theme, ctx, number)
    _box(slide, grid, 0.059, 0.187, 0.885, 0.120, theme.primary, name=f"lf:{data.id}:decorative_problem_bg")
    prob_color = choose_text_color(theme.primary, preferred="FFFFFF", min_ratio=WCAG_NORMAL_TEXT_MIN_RATIO)
    _text_box(slide, grid, 0.077, 0.200, 0.844, 0.100, data.problem, size=18, color=prob_color, font=ctx.body_font, bold=True, valign=MSO_ANCHOR.MIDDLE, lang=ctx.lang, name=f"lf:{data.id}:problem", theme=theme, profile=ctx.profile)
    _add_bullets(slide, grid, data.steps, 0.075, 0.353, 0.555, 0.460, theme, ctx, size=17, name=f"lf:{data.id}:steps")
    answer_bg = "E6F4F1"
    _box(slide, grid, 0.657, 0.355, 0.266, 0.400, answer_bg, line=theme.secondary, name=f"lf:{data.id}:decorative_answer_bg")
    answer_label_color = choose_text_color(answer_bg, preferred=theme.secondary, min_ratio=WCAG_NORMAL_TEXT_MIN_RATIO)
    _text_box(slide, grid, 0.679, 0.393, 0.221, 0.051, "Answer", size=18, color=answer_label_color, font=ctx.title_font, bold=True, align=PP_ALIGN.CENTER, lang=ctx.lang, name=f"lf:{data.id}:answer_label", theme=theme, profile=ctx.profile)
    _text_box(slide, grid, 0.679, 0.467, 0.221, 0.240, data.answer, size=21, color=choose_text_color(answer_bg, preferred=theme.primary, min_ratio=WCAG_LARGE_TEXT_MIN_RATIO), font="Cambria Math", bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE, lang=ctx.lang, name=f"lf:{data.id}:answer", theme=theme, profile=ctx.profile)
    _add_footer(slide, grid, data, spec, theme, ctx)


def _render_exercise(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, theme.primary, profile=ctx.profile)
    title_color = choose_text_color(theme.primary, preferred="FFFFFF", min_ratio=WCAG_LARGE_TEXT_MIN_RATIO)
    tag_color = choose_text_color(theme.primary, preferred="FFD1A9", min_ratio=WCAG_NORMAL_TEXT_MIN_RATIO)
    hints_color = choose_text_color(theme.primary, preferred="DDE7F0", min_ratio=WCAG_NORMAL_TEXT_MIN_RATIO)
    title_pt = fit_title_font_size(data.title, grid.w(0.855), grid.h(0.135), base_pt=34, min_pt=20)

    _populate_title_shape(slide, grid, 0.063, 0.160, 0.855, 0.135, data.title, size=title_pt, color=title_color, theme=theme, ctx=ctx, slide_id=data.id)
    _text_box(slide, grid, 0.063, 0.073, 0.090, 0.053, "APPLY", size=13, color=tag_color, font=ctx.body_font, bold=True, lang=ctx.lang, name=f"lf:{data.id}:tag")
    _box(slide, grid, 0.063, 0.333, 0.859, 0.333, "FFFFFF", name=f"lf:{data.id}:decorative_prompt_bg")
    _text_box(slide, grid, 0.090, 0.360, 0.806, 0.280, data.prompt or data.subtitle, size=24, color=theme.primary, font=ctx.body_font, bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE, lang=ctx.lang, name=f"lf:{data.id}:prompt", theme=theme, profile=ctx.profile)
    if data.bullets:
        _text_box(slide, grid, 0.075, 0.720, 0.833, 0.130, "  •  ".join(data.bullets), size=15, color=hints_color, font=ctx.body_font, align=PP_ALIGN.CENTER, lang=ctx.lang, name=f"lf:{data.id}:hints")
    citations = _format_slide_citations(data, spec)
    if citations:
        _text_box(slide, grid, 0.505, 0.946, 0.445, 0.032, citations, size=9, color=hints_color, font=ctx.body_font, align=PP_ALIGN.RIGHT, margin=0.01, lang=ctx.lang, name=f"lf:{data.id}:citations")


def _render_summary(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, profile=ctx.profile)
    _add_header(slide, grid, data.title, data.id, theme, ctx, number)
    items = data.bullets or _paragraphs(data)
    num_color = choose_text_color(theme.background, preferred=theme.accent, min_ratio=WCAG_LARGE_TEXT_MIN_RATIO)
    yf = 0.207
    for index, item in enumerate(items[:4], 1):
        _text_box(slide, grid, 0.069, yf, 0.038, 0.073, str(index), size=22, color=num_color, font=ctx.title_font, bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE, lang=ctx.lang, name=f"lf:{data.id}:summary_{index}_num", theme=theme, profile=ctx.profile)
        _text_box(slide, grid, 0.122, yf, 0.784, 0.120, item, size=21, color=theme.primary, font=ctx.body_font, bold=True, valign=MSO_ANCHOR.MIDDLE, lang=ctx.lang, name=f"lf:{data.id}:summary_{index}", theme=theme, profile=ctx.profile)
        yf += 0.165
    _add_footer(slide, grid, data, spec, theme, ctx)


# --- Content model v2 slide renderers (ENH-12 mid-term) ---


def _render_image(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, profile=ctx.profile)
    _add_header(slide, grid, data.title, data.id, theme, ctx, number)
    if data.image:
        _add_embedded_picture(slide, grid, data.image, 0.080, 0.190, 0.840, 0.580, name=f"lf:{data.id}:image")
        caption = data.image.get("caption") or data.subtitle
        if caption:
            _text_box(slide, grid, 0.062, 0.800, 0.876, 0.100, str(caption), size=16, color=theme.muted, font=ctx.body_font, align=PP_ALIGN.CENTER, lang=ctx.lang, name=f"lf:{data.id}:caption")
    _add_footer(slide, grid, data, spec, theme, ctx)


def _render_table(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, profile=ctx.profile)
    _add_header(slide, grid, data.title, data.id, theme, ctx, number)
    table_spec = data.table or {}
    headers = [str(h) for h in table_spec.get("headers", [])]
    rows = table_spec.get("rows", [])
    n_cols = max(1, len(headers))
    n_rows = len(rows) + 1
    table_shape = slide.shapes.add_table(
        n_rows,
        n_cols,
        Inches(grid.x(0.060)),
        Inches(grid.y(0.190)),
        Inches(grid.w(0.880)),
        Inches(grid.h(0.660)),
    )
    _set_alt_text(
        table_shape,
        f"Table titled '{data.title}' with {n_cols} columns ({', '.join(headers)}) and {len(rows)} rows.",
        name=f"lf:{data.id}:table",
    )
    tbl = table_shape.table
    hdr_text_color = choose_text_color(theme.primary, preferred="FFFFFF", min_ratio=WCAG_NORMAL_TEXT_MIN_RATIO)
    for col_idx, header_text in enumerate(headers):
        cell = tbl.cell(0, col_idx)
        cell.fill.solid()
        cell.fill.fore_color.rgb = _rgb(theme.primary)
        p = cell.text_frame.paragraphs[0]
        p.alignment = PP_ALIGN.LEFT
        run = p.add_run()
        run.text = header_text
        run.font.name = ctx.body_font
        run.font.size = Pt(14)
        run.font.bold = True
        run.font.color.rgb = _rgb(hdr_text_color)
        _set_run_lang(run, ctx.lang)
    for row_idx, row in enumerate(rows, start=1):
        bg = theme.surface if row_idx % 2 == 1 else "EEF2F5"
        for col_idx, cell_val in enumerate(row[:n_cols]):
            cell = tbl.cell(row_idx, col_idx)
            cell.fill.solid()
            cell.fill.fore_color.rgb = _rgb(bg)
            p = cell.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.LEFT
            run = p.add_run()
            run.text = str(cell_val)
            run.font.name = ctx.body_font
            run.font.size = Pt(13)
            run.font.color.rgb = _rgb(theme.text)
            _set_run_lang(run, ctx.lang)
    _add_footer(slide, grid, data, spec, theme, ctx)


def _render_code(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, profile=ctx.profile)
    _add_header(slide, grid, data.title, data.id, theme, ctx, number)
    code_spec = data.code or {}
    source = str(code_spec.get("source", ""))
    language = str(code_spec.get("language", "")).strip()
    _box(slide, grid, 0.060, 0.190, 0.880, 0.670, "1E293B", line=theme.primary, name=f"lf:{data.id}:decorative_code_bg")
    if language:
        _text_box(slide, grid, 0.080, 0.200, 0.250, 0.040, language.upper(), size=10, color="CBD5E1", font=ctx.body_font, bold=True, lang=ctx.lang, name=f"lf:{data.id}:code_lang")
    _text_box(slide, grid, 0.075, 0.245, 0.850, 0.595, source, size=14, color="F8FAFC", font="Consolas", lang=ctx.lang, name=f"lf:{data.id}:code", descr=f"Code block ({language or 'plain text'})")
    _add_footer(slide, grid, data, spec, theme, ctx)


def _render_callout(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, profile=ctx.profile)
    _add_header(slide, grid, data.title, data.id, theme, ctx, number)
    callout_spec = data.callout or {}
    tone = str(callout_spec.get("tone", "info"))
    accent_color = theme.accent if tone == "warning" else (theme.secondary if tone == "tip" else theme.primary)
    heading = str(callout_spec.get("heading", "")).strip()
    body = str(callout_spec.get("text", "")).strip() or data.subtitle or (" ".join(_paragraphs(data))) or (" • ".join(data.bullets))
    _box(slide, grid, 0.080, 0.220, 0.840, 0.560, theme.surface, line=accent_color, name=f"lf:{data.id}:decorative_callout_card")
    _box(slide, grid, 0.080, 0.220, 0.015, 0.560, accent_color, radius=False, name=f"lf:{data.id}:decorative_callout_stripe")
    if heading:
        _text_box(slide, grid, 0.120, 0.250, 0.760, 0.080, heading, size=22, color=accent_color, font=ctx.title_font, bold=True, lang=ctx.lang, name=f"lf:{data.id}:callout_heading")
        _text_box(slide, grid, 0.120, 0.350, 0.760, 0.390, body, size=20, color=theme.text, font=ctx.body_font, valign=MSO_ANCHOR.TOP, lang=ctx.lang, name=f"lf:{data.id}:callout", theme=theme, profile=ctx.profile)
    else:
        _text_box(slide, grid, 0.120, 0.260, 0.760, 0.480, body, size=22, color=theme.primary, font=ctx.body_font, bold=True, valign=MSO_ANCHOR.MIDDLE, lang=ctx.lang, name=f"lf:{data.id}:callout", theme=theme, profile=ctx.profile)
    _add_footer(slide, grid, data, spec, theme, ctx)


def _render_agenda(slide, grid: LayoutGrid, data: SlideSpec, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int, issues: list[ValidationIssue]) -> None:
    _remove_unused_placeholders(slide, {0})
    _set_background(slide, theme, profile=ctx.profile)
    _add_header(slide, grid, data.title, data.id, theme, ctx, number)
    items = [f"{idx:02d}  {item}" for idx, item in enumerate((data.bullets or data.steps)[:8], start=1)]
    _box(slide, grid, 0.056, 0.193, 0.009, 0.660, theme.secondary, radius=False, name=f"lf:{data.id}:decorative_agenda_bar")
    _add_bullets(slide, grid, items, 0.084, 0.200, 0.818, 0.660, theme, ctx, size=20, name=f"lf:{data.id}:agenda")
    _add_footer(slide, grid, data, spec, theme, ctx)


def _render_references_slide(slide, grid: LayoutGrid, spec: PresentationSpec, theme: ThemeSpec, ctx: _RenderContext, number: int) -> None:
    """Render an automatic References slide from spec.sources (ENH-12)."""
    _remove_unused_placeholders(slide, {0})
    slide_id = "slide_references"
    _set_background(slide, theme, profile=ctx.profile)
    _add_header(slide, grid, "References", slide_id, theme, ctx, number)
    entries: list[str] = []
    for src_id, src in spec.sources.items():
        title = str(src.get("title", src_id)).strip()
        locator = str(src.get("citation") or src.get("url") or "").strip()
        entries.append(f"{title} — {locator}" if locator else title)
    _add_bullets(slide, grid, entries, 0.065, 0.193, 0.870, 0.700, theme, ctx, size=16, name=f"lf:{slide_id}:references")
    footer_color = choose_text_color(theme.background, preferred=theme.muted, min_ratio=WCAG_NORMAL_TEXT_MIN_RATIO)
    _field_box(slide, grid, 0.056, 0.946, 0.440, 0.032, "ftr", spec.title, slide_id=slide_id, size=9, color=footer_color, font=ctx.body_font, align=PP_ALIGN.LEFT, lang=ctx.lang, name=f"lf:{slide_id}:footer")


_ZIP_FIXED_TIMESTAMP: tuple[int, int, int, int, int, int] = (2026, 1, 1, 0, 0, 0)
_CORE_XML_TS_RE = re.compile(
    rb"(<dcterms:(?:created|modified)\b[^>]*>)[^<]*(</dcterms:(?:created|modified)>)"
)


def _normalize_ooxml_zip_bytes(
    raw_bytes: bytes,
    *,
    extra_entries: dict[str, bytes] | None = None,
) -> bytes:
    """Repack an OOXML archive (PPTX or embedded XLSX) with deterministic timestamps."""
    src = io.BytesIO(raw_bytes)
    dst = io.BytesIO()
    members: dict[str, bytes] = {}
    with zipfile.ZipFile(src, "r") as zin:
        for info in zin.infolist():
            payload = zin.read(info.filename)
            lower = info.filename.lower()
            if lower.endswith(".xlsx"):
                payload = _normalize_ooxml_zip_bytes(payload)
            elif lower == "docprops/core.xml":
                payload = _CORE_XML_TS_RE.sub(rb"\g<1>2026-01-01T00:00:00Z\g<2>", payload)
            members[info.filename] = payload
    if extra_entries:
        members.update(extra_entries)
    with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for filename in sorted(members):
            new_info = zipfile.ZipInfo(filename=filename, date_time=_ZIP_FIXED_TIMESTAMP)
            new_info.compress_type = zipfile.ZIP_DEFLATED
            new_info.external_attr = 0o644 << 16
            zout.writestr(new_info, members[filename])
    return dst.getvalue()


def _normalize_pptx_file(path: Path, *, provenance: dict[str, Any] | None = None) -> None:
    extra: dict[str, bytes] = {}
    if provenance is not None:
        extra["docProps/lectureforge-provenance.json"] = json.dumps(
            provenance, indent=2, sort_keys=True, ensure_ascii=False
        ).encode("utf-8")
    path.write_bytes(_normalize_ooxml_zip_bytes(path.read_bytes(), extra_entries=extra))


def _select_layout(presentation: Any, slide_type: str, profile: str, has_image: bool = False):
    if profile != "template_v2":
        return presentation.slide_layouts[6]
    # Template layouts: 0=Title Slide, 1=Title and Content, 2=Section Header, 3=Two Content, 4=Title Only, 5=Blank
    if slide_type == "title":
        return presentation.slide_layouts[0]
    if slide_type == "section":
        return presentation.slide_layouts[2]
    if slide_type == "bullets" and not has_image:
        return presentation.slide_layouts[1]
    if slide_type in {"two_column", "comparison"}:
        return presentation.slide_layouts[3]
    return presentation.slide_layouts[4]


def render_presentation(
    spec: PresentationSpec,
    output_path: str | Path,
    equations_dir: str | Path,
    *,
    project_id: str | None = None,
    version: str | None = None,
    ir_sha256: str | None = None,
    slide_hashes: dict[str, str] | None = None,
    renderer_profile: str = RENDERER_PROFILE,
) -> CompileResult:
    if renderer_profile not in SUPPORTED_RENDERER_PROFILES:
        raise ValueError(
            f"Unsupported renderer_profile '{renderer_profile}'. "
            f"Choose one of: {', '.join(SUPPORTED_RENDERER_PROFILES)}"
        )

    output_path, equations_dir = Path(output_path), Path(equations_dir)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if renderer_profile == "template_v2" and DEFAULT_TEMPLATE_PATH.is_file():
        presentation = Presentation(str(DEFAULT_TEMPLATE_PATH))
    else:
        presentation = Presentation()

    slide_w, slide_h = SLIDE_DIMENSIONS.get(spec.theme.aspect_ratio, SLIDE_DIMENSIONS["16:9"])
    presentation.slide_width, presentation.slide_height = Inches(slide_w), Inches(slide_h)
    grid = LayoutGrid(width=slide_w, height=slide_h)
    ctx = _resolve_render_context(spec, renderer_profile)

    # Core document properties and ENH-07 provenance metadata
    resolved_author = spec.author or os.environ.get("LECTUREFORGE_DEFAULT_AUTHOR", "").strip() or "LectureForge"
    resolved_slide_hashes = slide_hashes if slide_hashes is not None else spec.slide_hashes()
    resolved_ir_sha256 = ir_sha256 or hashlib.sha256(
        json.dumps(spec.to_dict(), indent=2, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    provenance: dict[str, Any] = {
        "schema_version": spec.schema_version,
        "renderer_version": LECTUREFORGE_VERSION,
        "renderer_profile": renderer_profile,
        "ir_sha256": resolved_ir_sha256,
        "slide_hashes": resolved_slide_hashes,
    }
    if project_id:
        provenance["project_id"] = project_id
    if version:
        provenance["version"] = version

    compact_provenance: dict[str, Any] = {
        "ir_sha256": resolved_ir_sha256[:16],
        "renderer_profile": renderer_profile,
        "renderer_version": LECTUREFORGE_VERSION,
        "schema_version": spec.schema_version,
        "slide_count": len(spec.slides),
    }
    if project_id:
        compact_provenance["project_id"] = project_id
    if version:
        compact_provenance["version"] = version

    core = presentation.core_properties
    core.title = spec.title[:255]
    core.subject = f"Audience: {spec.audience}"[:255]
    core.author = resolved_author[:255]
    core.language = ctx.lang[:255]
    core.keywords = f"lectureforge;schema_version={spec.schema_version};renderer_profile={renderer_profile}"[:255]
    core.comments = json.dumps(compact_provenance, sort_keys=True, separators=(",", ":"))[:255]

    renderers = {
        "title": _render_title,
        "section": _render_section,
        "concept": _render_concept,
        "bullets": _render_bullets,
        "two_column": _render_two_column,
        "equation_explanation": _render_equation,
        "comparison": _render_comparison,
        "chart": _render_chart,
        "process": _render_process,
        "worked_example": _render_worked_example,
        "exercise": _render_exercise,
        "summary": _render_summary,
        "image": _render_image,
        "table": _render_table,
        "code": _render_code,
        "callout": _render_callout,
        "agenda": _render_agenda,
    }
    equation_files: list[Path] = []
    render_issues: list[ValidationIssue] = []
    for number, slide_spec in enumerate(spec.slides, 1):
        layout = _select_layout(presentation, slide_spec.type, renderer_profile, has_image=bool(slide_spec.image))
        slide = presentation.slides.add_slide(layout)
        renderers[slide_spec.type](slide, grid, slide_spec, spec, spec.theme, ctx, number, render_issues)
        _notes(slide, slide_spec, spec)
        if slide_spec.equations:
            equation_files.extend(_write_equation_assets(slide_spec, equations_dir))

    slide_ids = [s.id for s in spec.slides]
    if spec.include_references_slide and spec.sources:
        ref_layout = _select_layout(presentation, "summary", renderer_profile)
        ref_slide = presentation.slides.add_slide(ref_layout)
        _render_references_slide(ref_slide, grid, spec, spec.theme, ctx, len(spec.slides) + 1)
        slide_ids.append("slide_references")

    issues = (
        validate_content(spec)
        + check_theme_contrast(spec.theme)
        + render_issues
        + validate_geometry(presentation, slide_ids=slide_ids)
    )
    errors = [issue for issue in issues if issue.severity == "error"]
    if errors:
        raise ValueError("Compilation stopped by validation errors: " + "; ".join(x.message for x in errors))
    presentation.save(str(output_path))
    _normalize_pptx_file(output_path, provenance=provenance)
    return CompileResult(output_path, issues, equation_files)


def write_validation_report(path: str | Path, result: CompileResult) -> None:
    Path(path).write_text(json.dumps({"issues": [item.to_dict() for item in result.issues]}, indent=2), encoding="utf-8")


__all__ = [
    "CompileResult",
    "DEFAULT_TEMPLATE_PATH",
    "LATEX_REPLACEMENTS",
    "LayoutGrid",
    "SUBSCRIPT",
    "SUPERSCRIPT",
    "convert_latex",
    "find_unsupported_latex_commands",
    "latex_to_display",
    "render_presentation",
    "resolve_language_locale",
    "write_validation_report",
]
