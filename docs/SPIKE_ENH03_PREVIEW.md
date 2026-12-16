# Spike Decision: ENH-03 Visual Preview (`PPTX -> PDF -> PNG`)

| Field | Value |
|---|---|
| Enhancement | ENH-03 Visual preview |
| Release | 0.5.0 (Phase 2 spike) |
| Target implementation | Phase 3 (0.7–1.0) |
| Status | **Decision recorded: Go with limits** |

---

## 1. Objective

Evaluate whether LectureForge can render generated PowerPoint (`.pptx`) decks to PNG slide previews using headless LibreOffice in a container, so that connected LLMs and users can visually inspect slides before opening or distributing the deck, without compromising the speed, determinism, or security of the primary MCP server.

---

## 2. Proposed Architecture

To protect the slim primary MCP image (`Dockerfile.mcp`, Python 3.12 without LibreOffice or TeX Live), visual preview runs in a **separate heavy worker image** (`Dockerfile.preview`) invoked asynchronously:

```text
MCP Host -> LectureForge MCP Server (slim image)
                |-- validate_presentation / render_presentation (fast, synchronous, <1s)
                \-- preview_presentation(project_id, version, slides)
                        |
                        v (cache lookup by ir_sha256 + renderer_version)
                Preview Worker Container (separate image, isolated)
                    1. soffice --headless --convert-to pdf lecture.pptx
                    2. pdffonts lecture.pdf  (detect font substitutions)
                    3. pdftoppm -png -r 150 lecture.pdf slide
                        |
                        v
                PNG images / contact sheet + font_replacements metadata
```

Key architectural rules:
- **Never blocks core tools:** `validate_presentation` and `render_presentation` stay pure Python in the slim server image. Preview runs in a separate worker process/container and is exposed via MCP asynchronous tasks once available (or a bounded async job handle).
- **Content-addressed caching:** Rendered PNGs are cached under the version's `ir_sha256` and `renderer_version` so repeated preview calls for the same version cost zero LibreOffice executions.
- **Advisory, not a validity gate:** Because LibreOffice rendering differs slightly from Microsoft PowerPoint on some fonts and kerning, visual previews advise the model and user rather than overriding deterministic validation.

---

## 3. Timing and Memory Budget

Expected resource envelopes for headless LibreOffice Impress (`soffice --headless --convert-to pdf`) followed by `pdftoppm -png -r 150` on a 2 vCPU container:

| Deck size | Estimated cold-start + convert time | Estimated warm convert time | Peak RSS memory | Proposed hard timeout |
|---|---|---|---|---|
| 12 slides (example deck) | 4.0 – 6.5 s | 1.8 – 3.0 s | 350 – 500 MiB | 30 s |
| 30 slides (typical lecture) | 7.0 – 11.0 s | 4.0 – 6.5 s | 450 – 650 MiB | 45 s |
| 100 slides (hard max) | 18.0 – 30.0 s | 12.0 – 20.0 s | 700 – 950 MiB | 90 s |

Budget constraints for Phase 3:
- Container memory limit: **1 GiB** (`--memory=1g --memory-swap=1g`), CPU limit **1–2 vCPU**.
- Default preview resolution: **150 DPI** (`~1920x1080` for 16:9, ~120–250 KB per PNG) or a **contact sheet** grid for decks over 12 slides to stay within MCP host image-payload limits.
- Per-request slide selection: `preview_presentation(project_id, version, slides=[...])` supports rendering a subset of slides (e.g., flagged overflow slides) to keep latency under 5 seconds.

---

## 4. Font Replacement Detection

The default LectureForge font stack targets `Aptos` / `Calibri` (body/headings) and `Cambria Math` (equations), which are proprietary Microsoft fonts not legally redistributable in Linux containers.

Detection pipeline inside the preview worker:
1. Bundle open metric-compatible fonts (`Carlito` for Calibri, `Liberation Sans` / `DejaVu Sans`, `STIX Two Math` for Cambria Math) in the preview image and configure `fontconfig` substitution aliases.
2. Run `pdffonts` on the intermediate PDF and inspect the `name` and `emb` columns against the fonts declared in the `.pptx` theme/runs.
3. Record any substituted font pairs (e.g., `Aptos -> Carlito`, `Cambria Math -> STIX Two Math`) in `font_replacements` on the preview response.
4. Surface a `preview-font-substituted` notice whenever a substitution occurs so the connected model knows line breaks may differ slightly from desktop PowerPoint.

---

## 5. Container Security and Isolation

LibreOffice has a large native C++ parser surface. Running it inside the primary MCP server container is unacceptable. The preview worker must enforce:

| Control | Setting |
|---|---|
| Image separation | Dedicated `Dockerfile.preview` (never installed in `Dockerfile.mcp`) |
| User | Non-root `USER 10001:10001` (`lectureforge`) |
| Network | `--network=none` (zero egress, blocks external DTD/image/link fetches) |
| Root filesystem | `--read-only` with bounded `--tmpfs /tmp:rw,noexec,nosuid,size=256m` and isolated `HOME=/tmp/lo-profile` per job |
| Linux capabilities | `--cap-drop=ALL`, `--security-opt=no-new-privileges:true` |
| Resource limits | Hard CPU, memory (`1 GiB`), PID limit (`--pids-limit=128`), and wall-clock timeout |
| Input hygiene | Only LectureForge-generated `.pptx` files from the version store; LibreOffice macro execution disabled |

---

## 6. Fidelity Comparison: LibreOffice vs. Microsoft PowerPoint

| Feature | LibreOffice Impress (headless) | Microsoft PowerPoint | Risk / Mitigation |
|---|---|---|---|
| Fractional 16:9 & 4:3 grid geometry | High match | Reference | Verified by `validate_geometry` and golden XML tests |
| Native OOXML bullets (`a:buChar`) | High match (minor indent delta of 1–3 px) | Reference | Acceptable for visual inspection |
| Slide number fields (`a:fld type="slidenum"`) | Renders correctly in PDF export | Reference | Confirmed in Phase 2 OOXML structure |
| Embedded Excel charts | Good match; occasional legend wrap difference | Reference | Flagged as advisory preview |
| Text line wrapping (`Aptos` vs `Carlito`) | ~2–5% width variance on long lines | Reference | Report `font_replacements`; keep Pillow fit estimator calibrated |
| Native OMML equations (Phase 3 ENH-05) | Good for standard math; occasional spacing shift | Reference | Test against `tests/fixtures/equations_corpus.json` in Phase 3 |

---

## 7. Written Decision

**Decision: Go with limits.**

Proceed to Phase 3 implementation of `preview_presentation` **only under the following mandatory limits**:
1. **Separate worker image:** LibreOffice and `poppler-utils` (`pdftoppm`, `pdffonts`) must live exclusively in `Dockerfile.preview`, never in `Dockerfile.mcp`.
2. **Strict sandbox isolation:** Non-root UID `10001`, `--network=none`, read-only root filesystem, `cap_drop: ALL`, memory/PID/timeout caps.
3. **Non-blocking execution:** Preview must run asynchronously and cache by `(ir_sha256, renderer_version)`; it must never block `validate_presentation` or `render_presentation`.
4. **Honest font reporting:** Every preview response must report `font_replacements` and state that previews are advisory rather than a hard validity gate.
5. **Trigger alignment (ENH-08):** Deploy the preview worker alongside the Phase 3 asynchronous job queue once ENH-08 Phase 2/3 storage interfaces are in place.
