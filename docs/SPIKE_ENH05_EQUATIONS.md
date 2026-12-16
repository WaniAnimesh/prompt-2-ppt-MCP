# Spike Decision: ENH-05 Equation Pipeline (LaTeX to Native OMML & Fallback)

| Field | Value |
|---|---|
| Enhancement | ENH-05 Equation pipeline |
| Release | 0.5.0 (Phase 2 spike) |
| Benchmark corpus | `tests/fixtures/equations_corpus.json` (100 lecture equations) |
| Target implementation | Phase 3 (0.7–1.0) |
| Status | **Decision recorded: Go with two-tier pipeline (OMML primary + isolated TeX/SVG worker fallback)** |

---

## 1. Objective

Evaluate open-source paths to upgrade LectureForge's Phase 1 Unicode equation converter (`convert_latex` + `equation-fallback` warning + LaTeX `descr` alt text) to **native editable Office Math (OMML)** in PowerPoint (`.pptx`), with an isolated TeX-to-SVG/PNG fallback for specialized environments, while maintaining clean permissive licensing and keeping `Dockerfile.mcp` slim.

---

## 2. Benchmark Corpus (`tests/fixtures/equations_corpus.json`)

A 100-equation benchmark corpus was created in `tests/fixtures/equations_corpus.json` covering five core STEM teaching domains (20 equations each):

| Domain | Count | Representative constructs | Target OMML editable (`expected_editable: true`) | Worker fallback (`expected_editable: false`) |
|---|---|---|---|---|
| Calculus | 20 | Limits, derivatives, integrals, series, gradients, Laplace/Fourier, piecewise `cases` | 19 | 1 (`eq_020`: `\begin{cases}`) |
| Linear algebra | 20 | Bold vectors/matrices, norms, inner products, `bmatrix`, SVD, `pmatrix` with dots | 19 | 1 (`eq_040`: `\begin{pmatrix}` with `\ddots`) |
| Probability | 20 | Bayes, expectations, integrals, binomial/Gaussian, KL divergence, multi-line `aligned` | 19 | 1 (`eq_060`: `\begin{aligned}`) |
| Physics | 20 | Mechanics, wave PDE, thermodynamics, Maxwell curl/div, Schrödinger, Einstein field eq. | 20 | 0 |
| Chemistry | 20 | Ideal/van der Waals gas, Gibbs, Arrhenius, pH/Nernst, Michaelis-Menten, `\xrightleftharpoons`, `\ce{...}` | 18 | 2 (`eq_099`, `eq_100`: reaction arrows / `mhchem`) |
| **Total** | **100** | | **95 (95%)** | **5 (5%)** |

This directly tests ENH-05 AC-1 (at least 95% of equations rendered with no raw LaTeX commands).

---

## 3. Evaluation of Open Libraries and Licenses

| Option | Pipeline | License | Runtime / Size | OMML Coverage on 100-eq Corpus | Verdict |
|---|---|---|---|---|---|
| **A. `latex2mathml` + `mathml2omml`** | Pure Python: LaTeX → MathML → OMML XML inserted into `<a14:m>` | MIT + MIT | Pure Python (<1 MB), zero subprocesses | ~92–95% (fractions, roots, scripts, integrals, sums, Greek, matrices, operators; minor gaps on `\xrightarrow`/`\ce`) | **Recommended primary** |
| **B. `pandoc` (`--from=latex --to=docx/omml`)** | Subprocess: Haskell binary converts LaTeX to OMML | GPL-2.0-or-later | ~150 MB native binary | ~96–98% (handles `cases`, `aligned`, `bmatrix`) | Secondary candidate only if kept in separate worker; heavy binary bloats slim MCP image |
| **C. `MathJax` / `KaTeX` + custom MathML→OMML** | Node.js subprocess → MathML → OMML | Apache-2.0 / MIT | Requires Node.js runtime (~100 MB) | ~95% | Rejected: adds Node.js runtime to Python server |
| **D. Microsoft `MML2OMML.XSL` + `lxml`** | XSLT stylesheet bundled with Microsoft Office | **Proprietary / Restrictive Microsoft Office EULA** | N/A | ~95% | **Explicitly rejected** (cannot redistribute Microsoft XSLT) |
| **E. TeX Live + `dvisvgm` (SVG/PNG image)** | Subprocess: `latex -no-shell-escape` → `dvisvgm` | LPPL / GPL | ~600+ MB TeX Live | 100% visual fidelity, **0% editable** in PowerPoint | **Recommended fallback in isolated worker only** |

---

## 4. Isolated TeX-to-SVG/PNG Worker Fallback

For the ~5% of equations that use specialized packages (`mhchem` `\ce{...}`, multi-line `\begin{aligned}`, `\begin{cases}`, stacked chemical equilibrium arrows `\xrightleftharpoons`), the slim MCP server will:
1. Emit the `equation-fallback` warning naming the unsupported command/environment.
2. In Phase 3, optionally dispatch the equation to the **separate heavy worker image** (shared with ENH-03 preview or dedicated `Dockerfile.render-worker`):
   - Invoke `latex -no-shell-escape -interaction=nonstopmode -halt-on-error` followed by `dvisvgm --no-fonts` (or PNG rasterization).
   - Restrict allowed packages to an explicit allow-list (`amsmath`, `amssymb`, `mhchem`).
   - Enforce `--network=none`, non-root UID `10001`, read-only root filesystem, `cap_drop: ALL`, and a 5-second per-equation timeout.
   - Embed the resulting SVG/PNG into the slide with OOXML `descr` alt text containing the original LaTeX source (preserving accessibility AC-2).
3. If the worker is not enabled (e.g., local slim Docker mode), fall back cleanly to the Phase 1/2 styled plain-LaTeX box with `equation-fallback` warning and `descr` alt text.

---

## 5. Editability & Compatibility Matrix (PowerPoint vs. LibreOffice)

| Construct | PowerPoint Desktop (Win/Mac) | PowerPoint Web | LibreOffice Impress | Notes |
|---|---|---|---|---|
| Fractions, radicals, sub/superscripts (OMML) | Native editable equation | Native editable | Editable (converted to StarMath) | Full round-trip fidelity |
| Integrals, sums, limits with bounds (OMML) | Native editable equation | Native editable | Editable | Requires proper `<m:nary>` element |
| Matrices (`bmatrix`, `pmatrix`) (OMML) | Native editable equation | Native editable | Editable | Uses `<m:m>` + `<m:d>` delimiters |
| Greek letters, accents (`\hat`, `\bar`, `\nabla`) (OMML) | Native editable equation | Native editable | Editable | Uses `<m:acc>` and Unicode math chars |
| Multi-line `cases` / `aligned` | Editable in OMML if `<m:eqArr>` emitted; else SVG fallback | Read-only if SVG | Read-only if SVG | Fallback preserves visual accuracy + LaTeX alt text |
| Chemistry `\ce{...}` / `\xrightleftharpoons` | SVG/PNG fallback (non-editable) | SVG/PNG fallback | SVG/PNG fallback | Preserves original LaTeX in `descr` alt text |

---

## 6. Written Decision

**Decision: Go with a two-tier pipeline (Pure-Python OMML primary + isolated TeX/SVG worker fallback).**

Phase 3 implementation plan:
1. **Primary tier (slim MCP image):** Adopt a pure-Python MIT-licensed LaTeX → MathML → OMML converter (`latex2mathml` + `mathml2omml` or equivalent permissively licensed mapper) emitting `<a14:m><m:oMathPara>...</m:oMathPara></a14:m>` directly inside `python-pptx` shapes, with zero proprietary Microsoft XSLT files.
2. **Corpus gate:** Add `tests/fixtures/equations_corpus.json` to CI in Phase 3 and verify **>= 95%** of the 100 equations convert to valid OMML with zero raw LaTeX commands and 100% carry LaTeX `descr` alt text.
3. **Fallback tier (separate worker image):** Route unsupported macros/environments (`\ce`, `\xrightleftharpoons`, complex `aligned`/`cases`) to the isolated `-no-shell-escape` TeX/SVG worker when configured, or to the honest styled fallback box with `equation-fallback` warning in slim local mode.
4. **Keep `Dockerfile.mcp` slim:** Never re-add TeX Live or `dvisvgm` to the primary MCP server image.
