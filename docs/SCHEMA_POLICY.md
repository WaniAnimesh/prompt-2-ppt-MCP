# LectureForge Presentation IR — Schema v1.0 Freeze & Deprecation Policy

| Field | Value |
|---|---|
| Schema version | `1` (Schema v1.0, frozen in LectureForge `1.0.0`) |
| Canonical schema | `schemas/presentation.schema.json` (Draft 2020-12) |
| MCP resource URI | `lectureforge://schema/presentation` |
| Limits resource URI | `lectureforge://limits` |
| Conformance suite | `tests/test_conformance.py` |

---

## 1. Schema v1.0 Freeze

Starting with LectureForge `1.0.0`, Presentation IR **Schema v1.0** (`schema_version: 1`) is formally frozen. Any Presentation IR document that validates against Schema v1.0 will remain valid across all `1.x` releases of LectureForge.

Schema v1.0 covers:
- Top-level `schema_version` (`1`), `presentation` (including `title`, `audience`, `slide_count`, `language`, optional `author`, `include_references_slide`), `theme` (`aspect_ratio`, palette colors), `slides` (1 to 100 slides), and `sources`.
- All **17 slide types**:
  - Core 12: `title`, `section`, `concept`, `bullets`, `two_column`, `comparison`, `process`, `equation_explanation`, `chart`, `worked_example`, `exercise`, `summary`.
  - Content model v2 (5): `image` (base64 + required `alt_text`, external URLs blocked), `table`, `code`, `agenda`, `callout`.
- All **6 chart types**: `column`, `line`, `horizontal_bar`, `stacked_bar`, `pie`, `scatter` (with optional `x_axis_title`, `y_axis_title`, `data_labels`, `number_format`).

---

## 2. Semantic Guarantees

Every `1.x` release upholding Schema v1.0 enforces four invariants:

1. **Validate–Render Parity:** No Presentation IR document that passes `validate_presentation` may fail in `render_presentation` due to schema, capacity, aspect ratio, or numeric errors.
2. **Zero Silent Content Loss:** Every capacity limit (item counts, slide count, text box fit) and unknown field is surfaced as a coded error or warning. The renderer never silently drops slides, bullets, steps, or equations.
3. **Deterministic Rendering:** Compiling the same canonical IR with the same `renderer_profile` and pinned `python-pptx` version produces byte-identical `lecture.pptx` and `source_bundle.zip` artifacts.
4. **Profile Reproducibility:** Each version's `manifest.json` records `schema_version`, `renderer_version`, `renderer_profile` (`template_v2`, `structured_v1`, or `legacy_v1`), `python_pptx_version`, and `ir_sha256`. Historical renderer profiles remain supported in `1.x` so older decks can be reproduced.

---

## 3. Additive vs. Breaking Changes

### Permitted in Schema v1.x (Non-Breaking / Additive)
- Adding a new optional property with a documented default value.
- Adding a new slide type or chart type to an existing enum.
- Relaxing a capacity limit (for example, raising a maximum length or count) while keeping `lectureforge://limits` synchronized.
- Adding new non-fatal warning codes in `docs/ERRORS.md`.

### Requires Schema v2 (`schema_version: 2`, Breaking)
- Removing or renaming an existing required or optional field without a deprecation cycle.
- Tightening a constraint so previously valid Schema v1.0 documents fail validation.
- Changing the semantic meaning or data type of an existing field.
- Removing an existing slide type or chart type.

When `schema_version: 2` is eventually introduced, LectureForge will continue validating and rendering `schema_version: 1` documents alongside v2 for at least one full major/minor migration window.

---

## 4. Deprecation Policy (1-Minor-Release Warning Window)

Before any field, alias, slide type, or behavior is removed or promoted from accepted to rejected:

1. **Release `1.N` (Deprecation Warning):** The feature continues to work, and `validate_presentation` emits a structured warning (with stable `code`, `path`, `slide_id`, and actionable `suggestion`) documenting the replacement. The deprecation is listed in `docs/ERRORS.md` and the release notes.
2. **Release `1.(N+1)` (Enforcement / Error):** After at least **one full minor release**, the deprecated construct is promoted to a validation error (following the `0.4.0` warning -> `0.5.0` error precedent established for `unknown-field`).
3. **Emergency security exceptions:** Security fixes (such as blocking SSRF URLs in `image` slides or unsafe archive paths) take effect immediately without a warning window and are documented in `docs/ERRORS.md`.

---

## 5. Conformance Suite

External tools, MCP hosts, and alternative renderers can verify Schema v1.0 compliance against `tests/test_conformance.py`. The conformance suite tests:
- Draft 2020-12 JSON Schema (`schemas/presentation.schema.json`) agreement with Python `validate_presentation_ir`.
- Parity between `validate_presentation_ir` and `render_presentation` across all 17 slide types and all 6 chart types.
- Rejection of unknown fields, capacity violations, non-finite numbers, SSRF image URLs, and decks exceeding `MAX_SLIDES`.
- Preservation of `schema_version`, `renderer_profile`, and `ir_sha256` in output manifests.
