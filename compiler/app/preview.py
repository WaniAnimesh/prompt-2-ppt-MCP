"""Visual slide preview service with hash caching and font-replacement reporting (ENH-03)."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any

from PIL import Image, ImageDraw, ImageFont


def _hex_to_rgb(hex_color: str, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    cleaned = str(hex_color or "").strip().lstrip("#")
    if len(cleaned) != 6:
        return fallback
    try:
        return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
    except ValueError:
        return fallback


def _load_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _wrap_text(text: str, max_chars: int) -> list[str]:
    words = str(text or "").split()
    if not words:
        return []
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        if len(current) + 1 + len(word) <= max_chars:
            current = f"{current} {word}"
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def _render_slide_pillow_png(
    slide: dict[str, Any],
    slide_number: int,
    total_slides: int,
    theme: dict[str, Any],
    *,
    width: int = 640,
    height: int = 360,
) -> bytes:
    """Render a deterministic advisory PNG preview of one slide using Pillow."""
    bg = _hex_to_rgb(theme.get("background", "F7F9FC"), (247, 249, 252))
    primary = _hex_to_rgb(theme.get("primary", "16324F"), (22, 50, 79))
    accent = _hex_to_rgb(theme.get("accent", "B43D0A"), (180, 61, 10))
    surface = _hex_to_rgb(theme.get("surface", "FFFFFF"), (255, 255, 255))
    text_color = _hex_to_rgb(theme.get("text", "1A2433"), (26, 36, 51))
    muted = _hex_to_rgb(theme.get("muted", "55606C"), (85, 96, 108))

    slide_type = str(slide.get("type", "bullets"))
    is_dark = slide_type in {"title", "section"}
    canvas_bg = primary if is_dark else bg
    fg_title = (255, 255, 255) if is_dark else primary
    fg_body = (225, 234, 244) if is_dark else text_color

    img = Image.new("RGB", (width, height), color=canvas_bg)
    draw = ImageDraw.Draw(img)

    # Accent bar
    draw.rectangle([0, 0, width, 8], fill=accent)

    title_font = _load_font(20)
    body_font = _load_font(13)
    small_font = _load_font(11)

    title = str(slide.get("title", "")).strip()
    y = 24
    for line in _wrap_text(title, 48)[:2]:
        draw.text((28, y), line, fill=fg_title, font=title_font)
        y += 26

    subtitle = str(slide.get("subtitle", "")).strip()
    if subtitle:
        for line in _wrap_text(subtitle, 64)[:2]:
            draw.text((28, y), line, fill=fg_body, font=body_font)
            y += 18

    y = max(y + 8, 86)

    if not is_dark:
        draw.rounded_rectangle([24, y - 6, width - 24, height - 34], radius=6, fill=surface, outline=(218, 224, 232))

    # Content preview by slide type
    lines_to_draw: list[str] = []
    if slide.get("bullets"):
        for bullet in slide["bullets"][:8]:
            lines_to_draw.append(f"• {bullet}")
    elif slide.get("steps"):
        for idx, step in enumerate(slide["steps"][:6], start=1):
            lines_to_draw.append(f"{idx}. {step}")
    elif slide.get("columns"):
        for col in slide["columns"][:2]:
            if isinstance(col, dict):
                lines_to_draw.append(f"[{col.get('heading', '')}]")
                for b in (col.get("bullets") or [])[:3]:
                    lines_to_draw.append(f"  • {b}")
                if col.get("text"):
                    lines_to_draw.append(f"  {col['text']}")
    elif slide.get("equations"):
        for eq in slide["equations"][:2]:
            lines_to_draw.append(f"Equation: {eq}")
    elif slide.get("chart"):
        chart = slide["chart"]
        lines_to_draw.append(f"Chart ({chart.get('type', 'column')}): {', '.join(map(str, chart.get('categories', [])))}")
    elif slide.get("table"):
        tbl = slide["table"]
        headers = tbl.get("headers", [])
        lines_to_draw.append(" | ".join(map(str, headers)))
        for row in (tbl.get("rows") or [])[:4]:
            lines_to_draw.append(" | ".join(map(str, row)))
    elif slide.get("code"):
        code_obj = slide["code"]
        src = code_obj.get("source", "") if isinstance(code_obj, dict) else str(code_obj)
        for code_line in src.splitlines()[:8]:
            lines_to_draw.append(code_line[:72])
    elif slide.get("problem"):
        lines_to_draw.append(f"Problem: {slide['problem']}")
        if slide.get("answer"):
            lines_to_draw.append(f"Answer: {slide['answer']}")
    elif slide.get("prompt"):
        lines_to_draw.append(f"Exercise: {slide['prompt']}")
    elif slide.get("content"):
        for para in slide["content"][:4]:
            lines_to_draw.append(str(para))

    cy = y + 4
    for raw_line in lines_to_draw:
        for wrapped in _wrap_text(raw_line, 66)[:2]:
            if cy > height - 48:
                break
            draw.text((36, cy), wrapped, fill=fg_body, font=body_font)
            cy += 18

    # Footer
    footer_text = f"{slide_type} | {slide_number}/{total_slides}"
    draw.text((28, height - 24), footer_text, fill=(200, 212, 224) if is_dark else muted, font=small_font)

    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def _build_contact_sheet(png_list: list[bytes], *, columns: int = 2) -> tuple[bytes, int, int]:
    """Assemble a grid contact sheet PNG from individual slide PNGs."""
    images = [Image.open(io.BytesIO(raw)) for raw in png_list]
    if not images:
        empty = Image.new("RGB", (320, 180), color=(240, 242, 245))
        buf = io.BytesIO()
        empty.save(buf, format="PNG")
        return buf.getvalue(), 320, 180

    thumb_w = 320
    thumb_h = max(180, int(round(thumb_w * (images[0].height / max(1, images[0].width)))))
    cols = max(1, min(columns, len(images)))
    rows = math.ceil(len(images) / cols)
    pad = 12
    sheet_w = cols * thumb_w + (cols + 1) * pad
    sheet_h = rows * thumb_h + (rows + 1) * pad
    sheet = Image.new("RGB", (sheet_w, sheet_h), color=(232, 236, 242))

    for idx, im in enumerate(images):
        resized = im.resize((thumb_w, thumb_h))
        r = idx // cols
        c = idx % cols
        x = pad + c * (thumb_w + pad)
        y = pad + r * (thumb_h + pad)
        sheet.paste(resized, (x, y))

    buf = io.BytesIO()
    sheet.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), sheet_w, sheet_h


def _inspect_pdf_fonts(pdf_path: Path, requested_fonts: list[str]) -> list[str]:
    """Use pdffonts (if installed) to detect font replacements."""
    pdffonts = shutil.which("pdffonts")
    if not pdffonts:
        return list(requested_fonts)
    try:
        proc = subprocess.run(
            [pdffonts, str(pdf_path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0:
            return list(requested_fonts)
        output_lower = proc.stdout.lower()
        replaced = [font for font in requested_fonts if font.lower() not in output_lower]
        return replaced
    except (OSError, subprocess.SubprocessError):
        return list(requested_fonts)


class PreviewService:
    """Visual preview generator with version-hash caching and font-replacement reporting."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir

    def _requested_fonts(self, ir: dict[str, Any]) -> list[str]:
        theme = ir.get("theme") if isinstance(ir, dict) else {}
        if not isinstance(theme, dict):
            theme = {}
        fonts = []
        for key, default in (("title_font", "Aptos"), ("body_font", "Aptos")):
            name = str(theme.get(key) or default).strip()
            if name and name not in fonts:
                fonts.append(name)
        return fonts

    def _render_via_libreoffice(
        self,
        pptx_path: Path,
        requested_fonts: list[str],
    ) -> tuple[list[bytes], list[str]] | None:
        soffice = shutil.which("soffice") or shutil.which("libreoffice")
        pdftoppm = shutil.which("pdftoppm")
        if not soffice or not pdftoppm:
            return None
        with tempfile.TemporaryDirectory(prefix="lf-preview-") as tmp:
            tmp_dir = Path(tmp)
            try:
                proc = subprocess.run(
                    [
                        soffice,
                        "--headless",
                        "--norestore",
                        "--nolockcheck",
                        f"-env:UserInstallation=file://{tmp_dir.as_posix()}/profile",
                        "--convert-to",
                        "pdf",
                        "--outdir",
                        str(tmp_dir),
                        str(pptx_path),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=45,
                    check=False,
                )
                pdf_path = tmp_dir / f"{pptx_path.stem}.pdf"
                if proc.returncode != 0 or not pdf_path.is_file():
                    return None
                fonts_replaced = _inspect_pdf_fonts(pdf_path, requested_fonts)
                prefix = tmp_dir / "slide"
                proc_img = subprocess.run(
                    [pdftoppm, "-png", "-r", "150", str(pdf_path), str(prefix)],
                    capture_output=True,
                    text=True,
                    timeout=45,
                    check=False,
                )
                if proc_img.returncode != 0:
                    return None
                png_paths = sorted(tmp_dir.glob("slide-*.png"))
                if not png_paths:
                    return None
                return [p.read_bytes() for p in png_paths], fonts_replaced
            except (OSError, subprocess.SubprocessError):
                return None

    def render_preview(
        self,
        *,
        project_id: str,
        version: str,
        pptx_path: Path,
        ir: dict[str, Any],
        cache_key: str,
        slides: list[int] | None = None,
        contact_sheet: bool = False,
    ) -> dict[str, Any]:
        """Generate or load cached PNG previews for the requested slides."""
        safe_key = hashlib.sha256(cache_key.encode("utf-8")).hexdigest()[:32]
        entry_dir = self.cache_dir / safe_key
        meta_path = entry_dir / "meta.json"

        ir_slides = ir.get("slides") if isinstance(ir, dict) else []
        if not isinstance(ir_slides, list):
            ir_slides = []
        total_slides = len(ir_slides)
        requested_fonts = self._requested_fonts(ir)

        cached = False
        if meta_path.is_file():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                png_files = sorted(entry_dir.glob("slide_*.png"))
                if len(png_files) == meta.get("slide_count", -1) and png_files:
                    all_pngs = [p.read_bytes() for p in png_files]
                    preview_backend = str(meta.get("preview_backend", "pillow-fallback"))
                    fonts_replaced = list(meta.get("fonts_replaced", []))
                    font_warning = meta.get("font_warning")
                    cached = True
                else:
                    all_pngs = []
            except (OSError, json.JSONDecodeError):
                all_pngs = []
        else:
            all_pngs = []

        if not cached:
            lo_result = self._render_via_libreoffice(pptx_path, requested_fonts)
            if lo_result is not None:
                all_pngs, fonts_replaced = lo_result
                preview_backend = "libreoffice"
                font_warning = (
                    f"LibreOffice substituted fonts ({', '.join(fonts_replaced)}); treat preview as advisory."
                    if fonts_replaced
                    else None
                )
            else:
                raw_theme = ir.get("theme") if isinstance(ir, dict) else None
                theme: dict[str, Any] = raw_theme if isinstance(raw_theme, dict) else {}
                aspect = str(theme.get("aspect_ratio", "16:9"))
                w, h = (640, 480) if aspect == "4:3" else (640, 360)
                all_pngs = [
                    _render_slide_pillow_png(
                        slide if isinstance(slide, dict) else {},
                        idx,
                        total_slides,
                        theme,
                        width=w,
                        height=h,
                    )
                    for idx, slide in enumerate(ir_slides, start=1)
                ]
                preview_backend = "pillow-fallback"
                fonts_replaced = list(requested_fonts)
                font_warning = (
                    f"Preview rendered with Pillow fallback (fonts replaced: {', '.join(fonts_replaced)}); "
                    "treat preview as advisory."
                )

            entry_dir.mkdir(parents=True, exist_ok=True)
            for idx, png_bytes in enumerate(all_pngs, start=1):
                (entry_dir / f"slide_{idx:04d}.png").write_bytes(png_bytes)
            meta_payload = {
                "cache_key": cache_key,
                "slide_count": len(all_pngs),
                "preview_backend": preview_backend,
                "fonts_replaced": fonts_replaced,
                "font_warning": font_warning,
            }
            meta_path.write_text(json.dumps(meta_payload, indent=2), encoding="utf-8")

        if slides is None:
            selected_indices = list(range(1, len(all_pngs) + 1))
        else:
            selected_indices = []
            for num in slides:
                if isinstance(num, int) and not isinstance(num, bool) and 1 <= num <= len(all_pngs):
                    if num not in selected_indices:
                        selected_indices.append(num)

        slide_items: list[dict[str, Any]] = []
        selected_pngs: list[bytes] = []
        for num in selected_indices:
            raw_png = all_pngs[num - 1]
            selected_pngs.append(raw_png)
            with Image.open(io.BytesIO(raw_png)) as im:
                width, height = im.size
            slide_id = None
            if 1 <= num <= len(ir_slides) and isinstance(ir_slides[num - 1], dict):
                slide_id = ir_slides[num - 1].get("id")
            slide_items.append(
                {
                    "slide_number": num,
                    "slide_id": slide_id,
                    "width": width,
                    "height": height,
                    "mime_type": "image/png",
                    "size_bytes": len(raw_png),
                    "image_base64": base64.b64encode(raw_png).decode("ascii"),
                }
            )

        result: dict[str, Any] = {
            "project_id": project_id,
            "version": version,
            "cache_key": cache_key,
            "cached": cached,
            "preview_backend": preview_backend,
            "fonts_replaced": fonts_replaced,
            "font_warning": font_warning,
            "slide_count": len(all_pngs),
            "slides": slide_items,
        }
        if contact_sheet:
            sheet_bytes, sw, sh = _build_contact_sheet(selected_pngs)
            result["contact_sheet"] = {
                "width": sw,
                "height": sh,
                "mime_type": "image/png",
                "size_bytes": len(sheet_bytes),
                "image_base64": base64.b64encode(sheet_bytes).decode("ascii"),
            }
        return result


__all__ = ["PreviewService"]
