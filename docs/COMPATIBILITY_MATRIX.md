# LectureForge Output Compatibility Matrix (Release 1.0.0)

This matrix documents how LectureForge `1.0.0` (`template_v2` default renderer profile) features behave across major presentation applications.

**Legend:**
- **Full** — Native support with full editability and visual fidelity.
- **Good** — Renders accurately with minor layout, spacing, or styling differences.
- **Partial** — Renders visibly, but with limited editability or platform caveats (see Notes).

---

## Feature Compatibility Matrix

| Feature (`template_v2`) | PowerPoint Desktop (Win/Mac) | PowerPoint Web | Apple Keynote | Google Slides | LibreOffice Impress | Notes |
|---|---|---|---|---|---|---|
| **Master, layouts & title placeholders** | **Full** | **Full** | **Full** | **Full** | **Full** | `template_v2` uses real `default_template.pptx` layouts and title placeholders; Outline View and screen readers detect slide titles. |
| **Theme colors & theme fonts (`a:schemeClr`)** | **Full** | **Full** | **Good** | **Good** | **Good** | Changing the presentation theme in PowerPoint updates themed shapes across all slides. Keynote/Slides import theme palette on open. |
| **Native OOXML bullets (`a:buChar`)** | **Full** | **Full** | **Full** | **Full** | **Good** | Pressing Enter continues the list natively. LibreOffice may vary bullet indent by 1–3 px. |
| **Slide number fields (`a:fld type="slidenum"`)** | **Full** | **Full** | **Full** | **Full** | **Full** | Automatically renumbers when slides are reordered or inserted. |
| **Native OMML equations (`<a14:m><m:oMathPara>`)** | **Full** | **Full** | **Partial** | **Partial** | **Good** | Native editable math in PowerPoint Desktop/Web; LibreOffice converts OMML to editable StarMath. Keynote and Google Slides may flatten complex OMML on import; LaTeX `descr` alt text is preserved. |
| **Equation fallback (`equation-fallback`)** | **Full** | **Full** | **Full** | **Full** | **Full** | Unsupported LaTeX macros/environments render in a styled monospace box with `equation-fallback` warning and original LaTeX in `descr` alt text. |
| **Tables (`table` slide type)** | **Full** | **Full** | **Full** | **Full** | **Full** | Native OOXML tables (`a:tbl`) with header row styling and editable cells. |
| **Charts (`column`, `line`, `horizontal_bar`, `stacked_bar`, `pie`, `scatter`)** | **Full** | **Full** | **Good** | **Good** | **Good** | Native OOXML charts with embedded Excel data, axis titles, `data_labels`, and `number_format`. Legend wrapping can differ slightly in LibreOffice/Keynote. |
| **Images (`image` slide type, base64 + `alt_text`)** | **Full** | **Full** | **Full** | **Full** | **Full** | Embedded directly in `ppt/media/` (no external URLs); `alt_text` written to OOXML `descr`. |
| **Code blocks (`code`), Callouts (`callout`), Agenda (`agenda`)** | **Full** | **Full** | **Full** | **Full** | **Full** | Styled native shapes using monospace / theme fonts; fully editable text. |
| **Alt text (`descr`), `lang` attribute & reading order** | **Full** | **Full** | **Good** | **Good** | **Good** | Title placeholder placed first in slide reading order; `descr` alt text on charts, equations, and images; BCP-47 `lang` on text runs; core properties (`title`, `author`, `subject`) populated. |
| **Visible citations & References slide** | **Full** | **Full** | **Full** | **Full** | **Full** | Slide footers display source keys/titles; `include_references_slide: true` appends a formatted References slide. |
| **PPTX provenance metadata** | **Full** | **Full** | **Partial** | **Partial** | **Good** | Stored in OOXML document properties and deterministic shape names (`lf_<slide_id>_...`). Re-exporting from Google Slides or Keynote may strip custom properties. |

---

## Known Font & Rendering Caveats

1. **Default fonts (`Aptos` / `Calibri` / `Cambria Math`):** Proprietary Microsoft fonts are present on Windows/macOS Office installations. On Linux containers (such as `Dockerfile.preview` running headless LibreOffice), `fontconfig` substitutes open metric-compatible fonts (`Liberation Sans` / `DejaVu Sans`). The `preview_presentation` tool detects and reports any substituted fonts in `fonts_replaced` so previews are treated as advisory.
2. **Renderer profiles:** Decks rendered with `template_v2` (default in `1.0.0`), `structured_v1` (`0.5.0`), or `legacy_v1` (`0.4.0`) record their `renderer_profile` in `manifest.json`. Use `structured_v1` or `legacy_v1` only when reproducing pre-`1.0.0` decks.
3. **Accessibility verification:** Automated XML structure and WCAG contrast checks run in CI (`tests/test_structure_and_a11y.py`). For institutional publishing, run Microsoft PowerPoint's built-in Accessibility Checker as a final sign-off step.
