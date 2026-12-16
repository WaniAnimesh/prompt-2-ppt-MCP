# LectureForge Enhancement Proposal

| Field | Value |
|---|---|
| Document ID | LF-ENH-001 |
| Product | LectureForge MCP (Python package `lectureforge`) |
| Baseline | Release 0.3.1, commit `3926bd0`, dated 2026-09-27 |
| Document date | 2026-12-13 |
| Status | Draft for owner review |
| Writing standard | ASD-STE100 style. See Appendix E for the rules used and their limits. |

---

## 1. Purpose and scope

### 1.1 Purpose

This document gives the root causes of the main technical and workflow problems in LectureForge. It then proposes enhancements. The order is fixed on purpose: understand first, then propose.

The document answers six questions:

1. How does the system work today?
2. Why does it work this way?
3. Which problems do users, operators, and developers have?
4. What causes each problem?
5. Which solutions exist, and what does each one cost?
6. Which solution is best, and how does it change over the next 3 to 5 years?

### 1.2 Scope

This document covers all of the repository:

- The MCP server (`compiler/app/mcp_server.py`, `mcp_service.py`, `remote_auth.py`).
- The renderer and validator (`render.py`, `models/`, `validation/`, `export.py`).
- The older local HTTP API and the Next.js frontend.
- The older AWS stack (`backend/`, `infrastructure/`, `worker.py`).
- The container, CI, and deployment files.

### 1.3 Out of scope

- This document does not change any code.
- This document does not give dates or staffing. The team size is not known. The roadmap uses order and dependencies.
- This document does not choose an identity provider or a cloud vendor for the owner.

### 1.4 How to read this document

| If you are a | Read first |
|---|---|
| Product owner | Sections 3, 8, 12, 15 |
| Architect | Sections 5, 6, 9, 10, 11 |
| QA lead | Sections 7.3, 14, Appendix A |
| Support engineer | Sections 7.4, 8 (each "Pain point"), 11 (ENH-11) |
| Performance engineer | Sections 7.5, 8 (PRB-08), Appendix A |

---

## 2. Terms used in this document

Each term has one meaning. The glossary in Appendix B gives the full list.

| Term | Meaning |
|---|---|
| Model | The large language model that the user already runs in an MCP host |
| Host | The application that runs the model and connects to MCP servers |
| Server | The LectureForge MCP server |
| IR | Presentation IR. The JSON description of a deck that the model sends to the server |
| Deck | A presentation: one IR and its rendered PowerPoint file |
| Version | One immutable render of a project. Named `v1`, `v2`, and so on |
| Artifact | A file that the server makes for a version, for example `lecture.pptx` |
| User | The human who asks the model for a deck. The main user is an educator |

---

## 3. Executive summary

### 3.1 What works well

The core design is sound. These parts must stay:

- The model writes the content. The server renders the file in a deterministic way. The same IR gives the same PowerPoint bytes (probe P2).
- Each render makes a new immutable version. A stale base version is rejected.
- The server writes into a staging folder first. It moves the folder into place only after the render succeeds.
- The server checks every identifier against a strict pattern. Path traversal does not work.
- Remote mode accepts only asymmetric JWT algorithms. It checks issuer, audience, expiry, and scope. Each user gets a separate storage root.

### 3.2 What does not work well

The promise of the product is: "The model writes the deck. LectureForge gives a correct, editable PowerPoint." This promise breaks in six places.

| # | Break in the promise | One-line evidence |
|---|---|---|
| 1 | The validator says "valid" for decks that the renderer changes or rejects | A 4:3 deck passes `validate_presentation` and then fails to render (P4) |
| 2 | The renderer drops content with no warning | A summary slide with 6 bullets shows 4 (P6) |
| 3 | Nothing checks whether text fits | Estimated text height 7.80 inches in a 4.90-inch box (P5) |
| 4 | The PowerPoint file is a drawing, not a structured document | 0 of 12 slides have a title placeholder (P3) |
| 5 | The user cannot always get the file | In Docker mode the server returns the path `/data/...`, not the host path (P14) |
| 6 | The system serves one user and one instance, and the limits are not enforced | 2,000 slides are accepted and take 27 seconds (P17) |

A seventh finding is about the repository. The repository contains two products: the new MCP server and an older AWS web application. Their code and documents disagree.

### 3.3 Root causes in brief

Seven root causes explain the ten problems in Section 8. Section 9 gives the full analysis.

| ID | Root cause |
|---|---|
| RC-A | The contract is implicit. The limits of the renderer are not in the schema or the validator. |
| RC-B | Validation is a side effect of object construction. It stops at the first error. |
| RC-C | The pipeline is blind. No check of the real output goes back to the model or the user. |
| RC-D | State is stored in files and protected by a process lock. This design fits one process only. |
| RC-E | The product change from AWS to MCP is not finished. Old code, old documents, and unused tools remain. |
| RC-F | The renderer treats a slide as a drawing. It does not use the structure that PowerPoint offers. |
| RC-G | The IR is the only source of truth. No path exists from a user's PowerPoint edit back to the IR. |

### 3.4 Recommended approach

Do the work in three phases. The order follows the dependencies between the changes.

| Phase | Theme | Main enhancements |
|---|---|---|
| 1. Trust the contract | Make "valid" mean "will render as intended" | ENH-01, ENH-09, ENH-10 (first part), ENH-11 (first part), ENH-06 (local part), ENH-08 (limits), ENH-05 (honest fallback) |
| 2. Fit and finish | Make the output look right and open correctly | ENH-02, ENH-04 (stage 1), ENH-06 (remote part), ENH-07 (provenance and diff), ENH-12 (short term), ENH-10 (evaluation), spikes for ENH-03 and ENH-05 |
| 3. Round trip and scale | Let users edit and let the system grow | ENH-03, ENH-07 (operations), ENH-04 (stage 2), ENH-05, ENH-08 (storage and asynchronous work, when triggered), ENH-12 (mid term) |
| After phase 3 | Brand and exchange | ENH-04 (user templates), ENH-07 (import), ENH-12 (long term) |

The first phase costs little and removes the most pain. It also gives the test base that the later phases need.

### 3.5 The ten problems at a glance

| ID | Problem | Root cause | Chosen response | Phase |
|---|---|---|---|---|
| PRB-01 | Text fit is not checked | RC-A, RC-C | ENH-02, ENH-03 | 2, 3 |
| PRB-02 | Content is lost with no warning | RC-A, RC-B | ENH-01 | 1 |
| PRB-03 | Validation stops at one error and differs from render | RC-A, RC-B | ENH-01 | 1 |
| PRB-04 | Output is a drawing, not a document | RC-F | ENH-04 | 2, 3 |
| PRB-05 | Equation and media pipeline is a stub; image has unused tools | RC-E | ENH-05, ENH-09 | 1, 3 |
| PRB-06 | The user cannot reliably get the file | RC-D, RC-E | ENH-06 | 1, 2 |
| PRB-07 | Revisions rewrite the whole deck and ignore user edits | RC-G | ENH-07 | 2, 3 |
| PRB-08 | Capacity and concurrency limits are implicit | RC-D | ENH-08 | 1, then by trigger |
| PRB-09 | Two products in one repository; documents disagree with code | RC-E | ENH-09 | 1 |
| PRB-10 | Test and support gaps | RC-A to RC-E | ENH-10, ENH-11 | 1 |

---

## 4. Method and evidence

### 4.1 Method

The author did these steps in order:

1. Read all documents, all source files, all tests, and all CI and deployment files.
2. Write down the behavior that the code gives. Do not trust the documents.
3. Run probes against the real compiler code to measure the behavior.
4. For each problem, ask "why" until a cause is found that the team can change.
5. Look for the design reason behind the current behavior.
6. List options. Compare them. Choose one.
7. Check the choice against risks, dependencies, and the long-term direction.

### 4.2 Evidence tags

Each claim has a tag. Use the tag to judge how much to trust the claim.

| Tag | Meaning |
|---|---|
| [M] | Measured. The author ran code and saw the result. Appendix A gives the data. |
| [C] | Code. The author read the code. The behavior follows from the code. |
| [E] | Estimated. The author calculated the value from a model, not from a real render. |
| [I] | Inferred. The author expects this behavior, but did not test it. A spike must confirm it. |
| [X] | External. The fact comes from a public source. The link is next to the claim. |

### 4.3 Probe environment

| Item | Value |
|---|---|
| Operating system | Windows, PowerShell |
| Python | 3.14.0 (the project targets 3.12 in Docker and CI) |
| python-pptx | 1.0.2 |
| Repository state | Unmodified. The probes ran from a temporary folder outside the repository. |

> **Note:** The probes use a Python version that is newer than the one in the container. Timing values will differ in the container. The relative findings do not depend on the Python version.

### 4.4 What the author did not measure

Do not assume these items. A spike must check each one.

| Not measured | Why | Effect on this document |
|---|---|---|
| Real slide rendering in PowerPoint or LibreOffice | LibreOffice is not installed on the probe machine | Text fit values are estimates [E] |
| Size and start time of the Docker image | The author did not build the image | Image claims are tagged [I] |
| Behavior of real MCP hosts with binary resources | No host test was done | PRB-06 host claims are tagged [I] |
| Cloud Run behavior under load | No deployment was available | PRB-08 claims about the service are tagged [I] |
| Font availability on user machines | Not testable here | Font claims are tagged [I] |

---

## 5. Baseline: how the system works today

### 5.1 Three delivery surfaces

| ID | Surface | Main files | State |
|---|---|---|---|
| S1 | MCP server (stdio and Streamable HTTP) | `mcp_server.py`, `mcp_service.py`, `remote_auth.py` | Current product. Release 0.3.x. |
| S2 | Local HTTP API and Next.js frontend | `server.py`, `planner.py`, `frontend/` | Older. Uses a template planner, not a model. |
| S3 | AWS stack: API Gateway, Lambda, Step Functions, Bedrock, Fargate | `backend/`, `infrastructure/`, `worker.py` | Older. Uses Bedrock to write the IR. |

All three surfaces share one renderer: `render.py` and `export.py`.

### 5.2 Size of the code

| Area | Files | Non-blank lines (approximate) |
|---|---|---|
| Renderer, model, validation, export | 4 | 620 |
| MCP server, service, auth | 3 | 630 |
| Older local API, planner, worker, CLI | 4 | 440 |
| AWS Lambda handlers | 3 | 700 |
| Infrastructure template | 1 | 520 |
| Frontend | 3 | 310 |
| Tests | 3 | 440 (26 tests) |

### 5.3 The MCP request flow today

```mermaid
flowchart LR
    User["User"] --> Host["MCP host"]
    Host <--> Model["Model"]
    Host -->|"stdio or HTTPS /mcp"| Server["LectureForge server"]
    Server --> Parse["PresentationSpec.from_dict<br/>stops at first error"]
    Parse --> Content["validate_content<br/>warnings for long title and dense bullets"]
    Content --> Render["render_presentation<br/>python-pptx, blank layout"]
    Render --> Geometry["validate_geometry<br/>shape frame inside slide"]
    Geometry --> Store[("Data directory<br/>projects / versions / output")]
    Store --> Catalog["Artifact catalog<br/>hash of every file"]
    Catalog --> Host
```

Read the flow as follows:

1. The model reads the schema and one example through MCP resources.
2. The model writes the full IR and calls `validate_presentation`.
3. The server builds a `PresentationSpec`. Any error stops the build and returns one message.
4. The model calls `render_presentation`. The server renders into a staging folder.
5. The renderer draws all shapes. After drawing, it checks only that each shape frame is inside the slide.
6. The server moves the staging folder to `versions/vN`. It writes `project.json` in an atomic way.
7. The server hashes every artifact and returns the catalog.

### 5.4 MCP tools

| Tool | Writes data | Note |
|---|---|---|
| `validate_presentation` | No | Returns at most one error |
| `render_presentation` | Yes | Needs the full IR. Accepts `expected_base_version` |
| `list_projects` | No | Reads every `project.json` |
| `get_project` | No | Hashes every artifact of every version |
| `list_versions` | No | Hashes every artifact of every version |
| `get_presentation_ir` | No | Returns the canonical IR |
| `get_artifact` | No | Returns metadata. Local mode adds a file path. |

The server also gives three resources (schema, example, artifact) and two prompts (author, revise).

### 5.5 Storage layout

```text
DATA_DIR/
  projects/                       local mode
  tenants/<sha256 prefix>/        remote mode, one folder per user
    projects/proj_<24 hex>/
      project.json                current state
      versions/vN/output/         lecture.pptx, lecture.json, source_bundle.zip,
                                  manifest.json, validation.json, lecture.py,
                                  README.md, equations/, assets/
```

One version stores 10 files for the 12-slide example (P9). The PPTX file is stored twice: once alone and once inside `source_bundle.zip` [C].

### 5.6 Remote deployment today

- One Cloud Run service. Settings: `--concurrency=1`, `--max-instances=1`, `--timeout=900`, 2 CPU, 2 GiB memory [C].
- A Cloud Storage bucket is mounted at `/data`. The mount is not a transactional file system [C].
- The container image is built from `Dockerfile.mcp`. It installs TeX Live, LibreOffice, Graphviz, Cairo, and `dvisvgm` [C].
- The server does not call any of these tools. A search of `compiler/` finds no use of `subprocess`, `matplotlib`, `graphviz`, `cairosvg`, or `numpy` [C].

### 5.7 Slide types and their fixed capacity

The renderer has 12 slide types. Each type has fixed boxes. The capacity below is in the code, but not in the schema.

| Slide type | Hidden limit in the renderer [C] |
|---|---|
| `summary` | First 4 items are drawn. Others are dropped. |
| `process` | First 5 steps are drawn. Others are dropped. |
| `concept` | The side list shows 4 items at most. |
| `equation_explanation` | Only the first equation is drawn. |
| `comparison`, `two_column` | Two columns only. Text size is fixed (17 or 19 points). |
| `exercise` | All bullets are joined into one line at 15 points. |
| All types | Slide size is 13.333 by 7.5 inches. The 4:3 option does not move the shapes. |

---

## 6. Why the current design looks like this

The repository has three commits, all dated 2026-09-27. The history does not show how the design changed. The design reasons below are inferred from version numbers, document wording, and code comments. The author tags them as inferred and asks the owner to confirm.

Evidence for a change in direction:

- `ARCHITECTURE.md` says "Bedrock authors Presentation IR". `MCP.md` says "No server-owned LLM".
- `planner.py` says "Bedrock replaces this planner in AWS".
- The AWS guide uses image tag `0.2.0`. The MCP release is `0.3.1`.

### 6.1 Decisions, reasons, and assumptions

| ID | Decision | Likely reason | Assumption inside the decision | Status of the assumption |
|---|---|---|---|---|
| D1 | The model writes the IR. The server renders. | The server holds no model key. The user picks the model. Output is testable and reproducible. | A model can write valid IR that fits the slides. | Partly true. No feedback loop exists (PRB-01, PRB-03). |
| D2 | Strict validation in the MCP path. No automatic repair. | Hidden repair changes the content of the user. Clear errors teach the model. | The model fixes all errors after one message. | Weak. The server reports one error at a time (P12). |
| D3 | Twelve fixed slide types | A small schema is easy for a model to use. The look is predictable. | Twelve types cover teaching decks. | True for version 1. It limits growth (ENH-12). |
| D4 | Blank layout and absolute coordinates | This is the shortest path in python-pptx. It gives a fixed look with no binary template. | The user presents the deck as it is. | Weak (PRB-04). |
| D5 | Immutable versions, staging folder, base-version check | Safe revisions. Easy audit. No half-written results. | None. | Strong. Keep. |
| D6 | Files and a process lock for state | No database to install. Works from one Docker command. | One process serves the data. | True for stdio. Not true for a shared service (PRB-08). |
| D7 | Remote: one instance, concurrency 1, mounted bucket | The mount is not transactional. One writer is the safest choice. | Few users and short renders. | True for a private beta. The docs say so. |
| D8 | Remote results show no server path | Do not disclose the server file system. | Another way to get the file exists. | False today (PRB-06). |
| D9 | One image with a heavy tool chain | The first plan was to render equations, graphs, and previews with these tools. | The code will use the tools soon. | Not true yet (PRB-05). |
| D10 | Equations drawn as Unicode text. The `.tex` file is kept. | No TeX call at run time. Fast tests. A later upgrade stays possible. | Simple equations dominate. | Unknown. No data exists. |
| D11 | Sources go to the speaker notes | Slides stay clean. | Teachers do not need citations on the slide. | Doubtful. Only notes hold sources (P15). |
| D12 | Stateless HTTP and JSON responses | Fits scale-to-zero hosting. | None. | Strong. Keep. |
| D13 | Every render needs the full IR | One simple rule. Easy base-version check. | Decks are small. Users edit only through the model. | Weak (PRB-07). |
| D14 | Keep the older local API and AWS stack | Do not break older work during the change. | The older work is still needed. | Unknown. The owner must decide. |

### 6.2 What this means for the proposal

- Do not reverse D1, D5, or D12. They give the product its value.
- Change D2, D4, D8, D11, and D13 at the edges. Keep their intent and add the missing parts.
- Ask the owner to decide on D6, D7, D9, and D14. The right answer depends on how many users the owner expects.

---

## 7. Analysis by role

Each role looks at the same system with a different question. The findings feed the problem register in Section 8.

### 7.1 Senior software architect

**Question:** Are the boundaries right, and will the structure hold when the product grows?

| Finding | Link |
|---|---|
| The boundary between model and renderer is right. The model owns content and the server owns layout. Keep it. | D1 |
| The contract exists in three places: the JSON schema, the Python constructors, and the AWS validator. No test links them. | PRB-02, PRB-03 |
| Capacity limits sit inside renderer functions, for example `items[:4]`. A contract must hold them. | PRB-02 |
| The service combines storage, versioning, rendering, and hashing in one class. A storage interface does not exist. This blocks object storage and multiple instances. | PRB-08 |
| The schema has no version field. The renderer has no version in the manifest. Old versions cannot be tied to the code that made them. | ENH-01, ENH-04 |
| The server depends on `python-pptx`. This library cannot create slide layouts from nothing. A template file is the way forward. | PRB-04 |
| The server depends on the MCP Python SDK in range `>=2,<3`. The SDK API is new [I]. A contract test per release is needed. | ENH-10 |
| The remote deployment ties to Google Cloud and a file mount. The AWS stack ties to AWS. Neither is behind an interface. | PRB-08, PRB-09 |

### 7.2 Product manager

**Question:** Does the user reach a usable deck with little rework?

The main user is an educator who prepares a lecture. The job is: "Give me a correct deck that I can teach from, with little editing." The table lists the rework steps that the user must do today.

| Rework step | Cause | Link |
|---|---|---|
| Fix text that runs out of its box | No fit check | PRB-01 |
| Find bullets that are missing | Silent drop | PRB-02 |
| Replace raw LaTeX on a slide | Weak equation drawing | PRB-05 |
| Add visible citations | Sources only in notes | PRB-04, ENH-12 |
| Apply the college template | No template support | PRB-04 |
| Find the file | Path and delivery gap | PRB-06 |
| Redo manual edits after a revision | IR is the only source | PRB-07 |

Other product findings:

- **Install friction.** The README tells the user to build the image from source. The image build installs TeX Live and LibreOffice. The build is long [I]. The pre-built image on GHCR is private by default (`REMOTE_DEPLOYMENT.md`). A user can pull it only after the owner makes it public.
- **Docker is not needed for what the code does today.** The renderer is pure Python. A user can run `uvx` or `pipx` if the package is on PyPI [I]. The publication status of the package is not known.
- **Remote mode has a high barrier.** The user must bring an OAuth or OIDC issuer. A single educator cannot do this easily.
- **Competition.** Hosts can make PowerPoint files without a server [I]. LectureForge must win on what a host does not give: fixed layouts, versions, accessibility, templates, and audit.
- **Personas.** Today the documents mention one user. At least five exist: the educator, the teaching assistant, the instructional designer, the institution administrator, and the host developer.

### 7.3 QA lead

**Question:** How do we know it works, and how do we know it still works after a change?

| Finding | Detail |
|---|---|
| Few tests | 26 tests. 12 for MCP service and auth, 14 in `test_system.py`. 8 of these 26 test the older AWS code. |
| One fixture | The 12-slide example deck is the only render fixture. It covers each slide type once, with short content. |
| No edge content | No test uses long text, many items, empty lists, 4:3, non-English text, or large decks. |
| No parity test | No test checks that `validate` and `render` agree. Probes P4 and P19 show they do not. |
| No schema test | No test checks that the JSON schema and the Python constructors accept the same inputs (P13). |
| No visual test | No test compares the rendered slide with a reference. |
| No deviation corpus in the MCP path | The AWS tests hold a good list of real model mistakes (theme as string, content as string, chart aliases). The MCP path does not use them. P18 shows one of them crashes the validator. |
| CI covers little | CI runs unit tests, the frontend build, and a container build. It has no lint, no type check, no coverage, no dependency audit, no image scan, and no run of the built container. |
| No lock file for Python | `requirements.txt` and `pyproject.toml` use ranges. Two builds can use different versions. |

**Test model for the future.** A deck can vary on these axes: 12 slide types, 4 content sizes (empty, normal, long, extreme), 2 aspect ratios, 3 themes, and several languages. The product of the axes is too large for manual tests. Use golden files for the normal case and generated cases for the rest (ENH-10).

### 7.4 Customer support engineer

**Question:** When a user reports a problem, can we find the cause in minutes?

The table gives the tickets that the author expects. For each ticket, it shows what support can see today.

| Expected ticket | Likely cause | What support can see today | Link |
|---|---|---|---|
| "I cannot find my file." | Docker path is a container path. Remote returns only a resource URI. | Nothing. No server log exists. | PRB-06 |
| "Text runs off the slide." | No fit check | Nothing. The manifest has no warning. | PRB-01 |
| "Some of my bullets are missing." | Silent drop in the renderer | The IR still holds all bullets. The slide shows fewer. Support must compare by hand. | PRB-02 |
| "It said valid, then it failed." | `validate` and `render` differ | A message such as "Shape 3 extends beyond the slide canvas". It has no slide number. | PRB-03 |
| "The equation looks wrong." | Unicode approximation | The `.tex` file exists. Support can read it, but cannot see the slide. | PRB-05 |
| "Fonts look different." | `Aptos` and `Cambria Math` are not on every machine [I] | Nothing | PRB-04 |
| "My edits are gone." | A revision rebuilds from IR | Nothing | PRB-07 |
| "I get 401." | JWT audience, issuer, scope, or URL mismatch | The 401 response. No reason is logged. | PRB-10 |
| "The server is slow or busy." | Concurrency 1 and a synchronous render | Nothing. No metric exists. | PRB-08 |
| "Stale revision." | The user or model used an old base version | A clear message. This one is good. | — |

**Main gap:** The `compiler` package has no logging and no metrics [C]. Support has no data. A request ID and a stable error code on every failure are the first fix (ENH-11).

### 7.5 Performance engineer

**Question:** What does it cost, and where does the cost grow?

| Measure | Value | Source |
|---|---|---|
| Render time, 12-slide example | 0.196 s | P1 |
| Render time per slide | 12.7 ms (30 slides), 9 ms (100 slides), 9.5 ms (500 slides), 13.5 ms (2,000 slides) | P17 |
| Python memory peak, 2,000 slides | 12.3 MB | P17 |
| PPTX size, 12 slides / 2,000 slides | 64.6 KB / 2.9 MB | P1, P17 |
| `get_project` time at 2, 6, 12 versions | 26, 68, 122 ms | P9 |
| Disk use, 12 versions of one 12-slide deck | 1.54 MB | P9 |
| Base64 size of the PPTX in a resource read | About 86 KB for the example | P10 |

Findings:

- **Render cost is linear and small.** Memory is not a problem. CPU time is small for normal decks.
- **Read cost grows with the number of versions.** `_artifact_catalog` computes the SHA-256 hash of every file on each read. The manifest already holds most hashes [C]. The server does not use them.
- **No cap on slides.** The schema says 100. The code has no limit. A request of 5 MiB can hold about 75,983 minimal slides (derived from P17). At the measured rate, this takes more than 15 minutes [E]. The service has `--concurrency=1`. One user can hold the only instance until the 900-second timeout [I].
- **The render is synchronous.** The tool call blocks until the render ends. Preview or equation tools will be slower. They need an asynchronous design. MCP has an experimental task feature for this ([MCP specification, tasks](https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks)).
- **Storage doubles the PPTX.** The file exists alone and inside the ZIP [C].
- **Cold start.** A large image makes a cold start slower [I]. Cloud Run scales to zero by default [I].
- **File mount cost.** A mounted bucket has a high cost for many small files [I]. One version holds 10 files.

---

## 8. Problem register with root-cause analysis

Each problem uses the same structure:

- **Observed behavior** and **evidence**.
- **Pain point**: who is hurt, and when.
- **Root cause chain**: a series of "why" steps that ends in a cause the team can change.
- **Design reason**: why the original design was a good choice at the time.
- **Assumption challenged**.
- **Secondary effects**: what happens if the team does nothing.

### PRB-01 Text fit is not checked

**Observed behavior.** The renderer draws text in boxes of fixed size. It never measures the text. The only geometry check tests whether a shape frame leaves the slide. The validator warns on counts (more than 6 bullets, title longer than 72 characters). It does not warn on text length.

**Evidence.**

- [E] Six bullets of 245 characters in the bullet slide: the text needs about 7.80 inches. The box is 4.90 inches high. The text ends at about 9.25 inches on a slide that is 7.50 inches high (P5). The manifest has no warning.
- [E] Five bullets of 110 characters need about 4.61 inches. This is 94 percent of the box. A small change in font or word length overflows it (P5).
- [E] A title of 72 wide characters at 30 points wraps to two lines. The title box holds one line (P5).
- [C] The `exercise` slide joins all bullets into one line at 15 points in a box 0.7 inches high. The `process` slide puts each label in a box 0.92 inches high at 16 points.

**Pain point.** The user opens the deck and finds text on top of other text or outside the slide. The user fixes it by hand. The model cannot know this happened. The user loses trust, and support gets a ticket.

**Root cause chain.**

1. Why does text overflow? The boxes have fixed sizes and the text length is free.
2. Why does the renderer not measure text? `python-pptx` has no layout engine. A measure needs font metrics. The default font `Aptos` is not on most build machines [I].
3. Why do count limits exist, but length limits do not? A count is easy to compute. It was a first rough guide for "too dense".
4. Why does nobody see the failure? The server never renders the slide to an image. LibreOffice is in the image, but no code calls it.
5. **Root cause:** No check of the real output goes back to the model or the validator (RC-C). The capacity of each layout is not in the contract (RC-A).

**Design reason.** The renderer must be deterministic and simple. The model must not write coordinates. Both rules are correct. They assumed that the model writes short text.

**Assumption challenged.** "A prompt that says 'avoid dense bullets' controls density." The AWS path in this repository needs up to 3 attempts. It also needs a repair layer for model output. This shows that a model does not follow instructions exactly.

**Secondary effects.** The user checks every slide by hand. The value of automatic generation falls. Models can cut too much text to be safe. This lowers the quality of the content.

### PRB-02 Content is lost with no warning

**Observed behavior.** The renderer drops content that does not fit its fixed design. The canonical IR also drops unknown fields. The validator reports "valid".

**Evidence.**

- [M] A summary slide with 6 bullets draws 4. A process slide with 7 steps draws 5. An equation slide with 3 equations draws 1. `validate_presentation` returns no issue (P6).
- [M] The fields `speaker_notes`, `image`, and `layout` pass validation and do not appear in the canonical IR (P11).
- [M] The schema marks `slide_count` as required. The code accepts a deck without it (P13).
- [C] The JSON schema has `additionalProperties: false` on slides. The code never runs the schema.

**Pain point.** A model that writes `speaker_notes` instead of `notes` loses the whole speaker script. Nobody is told. The saved IR also lacks the text, so a later revision cannot recover it.

**Root cause chain.**

1. Why is content lost? Capacity limits are constants inside render functions (`items[:4]`, `steps[:5]`).
2. Why does the validator not know them? The contract (schema and constructors) does not include them.
3. Why are unknown fields not rejected? The constructors read only the keys that they know. The schema is not run by the server.
4. Why do two definitions exist? A person wrote the schema as documentation for the model, and wrote the constructors as the implementation. One example deck is the only link.
5. **Root cause:** RC-A (implicit contract) and RC-B (validation as a side effect of construction).

**Design reason.** A small, forgiving constructor is easy to write. A schema in a file is easy for a model to read.

**Assumption challenged.** "The model sends only the fields in the schema." Models invent fields. This is a known behavior. The AWS code in this repository already repairs several model mistakes.

**Secondary effects.** The IR is the source of truth for all revisions (D13). Loss in one version continues in all later versions.

### PRB-03 Validation stops at one error and differs from render

**Observed behavior.** `validate_presentation` returns at most one error. It does not give the slide ID. It passes some decks that the render step rejects or crashes on. Some messages are wrong.

**Evidence.**

- [M] Three errors in one deck: the validator returns the first one only. `slide_id` is `null` (P12).
- [M] A 4:3 deck is valid in `validate_presentation`. The render fails with the message "Shape 3 extends beyond the slide canvas" and similar text. The message has no slide number (P4).
- [M] A chart value `NaN` is valid in `validate_presentation`. The render fails with a `TypeError` from the spreadsheet library that the chart code uses (P19). This message does not tell the model which slide to fix.
- [M] A theme written as a string (`"TechBlue"`) causes an unhandled `AttributeError` in `validate` (P18). The AWS validator repairs this exact mistake.
- [M] `slide_count: "12"` returns "slide_count is 12, but 12 slides were supplied" (P18). A slide ID with a space returns "id is required" (P18).
- [C] The error rules in `validate_content` cannot fire. The constructors raise first. Only the two warnings can fire.

**Pain point.** The prompt tells the model to "correct every error". The server reports one error at a time. A deck with N mistakes needs N round trips. A host can ask the user to approve each tool call [I]. When the render fails after a valid result, the model gets a message that it cannot use.

**Root cause chain.**

1. Why one error? The constructors raise an exception at the first problem.
2. Why do the constructors validate? This is the shortest way to get a typed object.
3. Why does render find new problems? The geometry check runs after the slides are drawn, and the numbers are checked only inside the chart library.
4. Why are there three copies of the rules? The AWS path needed a repair layer. The MCP path kept the strict half. Nobody merged them.
5. **Root cause:** RC-B (validation as a side effect) and RC-A (render rules not in the validator).

**Design reason.** In the AWS path, no human is in the loop. A repair layer avoids a failed job. In the MCP path, the model can retry, so strict errors seemed enough.

**Assumption challenged.** "One clear error is enough, because the model will fix it and retry." The cost is paid in tokens, time, and user approvals.

**Secondary effects.** The prompt promises behavior that the server does not give. A model can stop after two failed tries and send a poor deck.

### PRB-04 The output is a drawing, not a document

**Observed behavior.** All slides use the Blank layout. All text sits in free text boxes at absolute positions. The file has no structure that PowerPoint tools use.

**Evidence.**

- [M] 12 of 12 slides use the layout `Blank`. 0 slides have a title placeholder. 0 placeholders exist (P3).
- [M] Bullets are typed characters (`"•  "`). The XML has 0 bullet elements (P3, P16).
- [M] Slide numbers are typed text such as `02`. They are not number fields (P3).
- [M] The file has 0 alt-text entries and 0 language attributes. The core properties for title and author are empty (P3, P16).
- [C] Colors are set on each shape as fixed values. A theme change in PowerPoint does not affect them.
- [M] Contrast ratios: white on the default accent color is 2.80:1 on section slides. The accent color on the page background is 2.61:1. The "Answer" label is 2.94:1. WCAG asks for 4.5:1 for normal text and 3:1 for large text (P8).
- [M] The process slide has 23 shapes. A manual edit needs many clicks (P3).
- [M] Citations appear only in the notes. 6 slides in the example have sources and none shows a citation on the slide (P15).

**Pain point.**

- The user reorders slides. The numbers are wrong.
- The user applies a college template. Nothing changes.
- The outline view shows no slide titles [I].
- An accessibility checker lists every slide [I].
- A screen reader has no slide title to read [I].
- A press of Enter in a bullet list does not behave like a real list [I].

**Root cause chain.**

1. Why are there no placeholders? The renderer uses the Blank layout.
2. Why Blank? `python-pptx` starts from a default template. A custom layout needs a template file made by hand. None exists.
3. Why was that accepted? "Editable" meant "not a picture".
4. Why was this not challenged? No requirement for templates or accessibility exists in the contract. `MCP.md` lists template extraction as a non-goal.
5. **Root cause:** RC-F. The renderer treats a slide as a drawing.

**Design reason.** This is the fastest way to a good-looking, deterministic deck. It needs no binary asset in the repository.

**Assumption challenged.** "The user presents the deck as it is." Educators adapt and reuse decks. Many institutions require templates and accessible files.

**Secondary effects.** The product describes itself as "editable". The user finds it hard to edit. This hurts the main product claim.

### PRB-05 The equation and media pipeline is a stub

**Observed behavior.** The equation slide shows an approximation of the LaTeX text in Unicode. Many commands remain as raw text. The "SVG" file is a text element, not a rendered formula. The image installs a large tool chain that the code never uses.

**Evidence.**

- [M] Examples of the output of `latex_to_display` (P7):

| LaTeX input | Slide text |
|---|---|
| `\theta_{t+1} = \theta_t - \eta \nabla L(\theta_t)` | `θₜ₊₁ = θₜ - η ∇ L(θₜ)` (good) |
| `\int_0^1 \sqrt{x}\,dx = \frac{2}{3}` | `\int₀¹ \sqrt{x} dx = (2)/(3)` (raw commands remain) |
| `\mathbf{A}\mathbf{x} = \lambda \mathbf{x}` | Unchanged (raw LaTeX) |
| `\frac{\partial L}{\partial w} = \frac{1}{n}\sum_{i=1}^{n} x_i` | `(∂ L)/(∂ w) = (1)/(n)Σᵢ₌₁ⁿ xᵢ` (hard to read) |
| `\begin{bmatrix}1&0\\0&1\end{bmatrix}` | Unchanged (raw LaTeX) |

- [C] `Dockerfile.mcp` installs `texlive-latex-base`, `texlive-latex-extra`, `dvisvgm`, `graphviz`, `libreoffice-impress`, `libcairo2`, and `libpangocairo`. `compiler/` calls none of them.
- [C] `pyproject.toml` lists `numpy`, `matplotlib`, `graphviz`, and `CairoSVG`. `compiler/` imports none of them. `boto3` is used only in `worker.py`.
- [C] `MCP.md` says the image "includes the native rendering utilities used for equations and export". The code does not use them.

**Pain point.** STEM lectures depend on equations. Raw commands on a slide are not acceptable. The image is larger than the code needs [I]. Each package adds security updates to track.

**Root cause chain.**

1. Why are equations approximate? The first version replaced a real TeX call with a small table of symbols.
2. Why are the tools installed? `ARCHITECTURE.md` plans a compiler that uses LaTeX, matplotlib, Graphviz, and LibreOffice.
3. Why did the code not follow? The AWS-to-MCP change came before the work was done.
4. **Root cause:** RC-E. The change is not finished.

**Design reason.** A stub keeps tests fast and avoids subprocess risks. Saving the `.tex` source keeps an upgrade possible.

**Assumption challenged.** "Simple equations dominate." No data exists. The only example has one equation.

**Secondary effects.** The documents claim a capability that the code does not have. Users trust the output. Security scans report issues in packages that give no value.

### PRB-06 The user cannot reliably get the file

**Observed behavior.** The server returns where it stored the file. It does not return how the user gets the file.

**Evidence.**

- [C] In local mode the artifact metadata contains `file_uri` and `path`. In the documented Docker setup, the server runs inside the container. The returned URI is `file:///data/projects/...` (P14). That path does not exist on the host. The host folder is the one that the user mounted.
- [C] In remote mode the metadata omits the path. The user gets the `lectureforge://` resource URI. The file travels as a base64 resource. The example PPTX needs about 86 KB of base64 text (P10).
- [I] A host can show resources to the model only. It can give the user no download button. The author did not test any host.
- [C] The bundle holds `lecture.py` and a README that call the build "reproducible". `lecture.py` imports `compiler.app.export`. This works only if the package is installed. The bundle ZIP differs between two renders of the same IR (P2). The PPTX does not.

**Pain point.** The most common first ticket is "where is my file?". The README tells the user to "open the returned PowerPoint artifact". In Docker mode this step does not work as written.

**Root cause chain.**

1. Why is the path wrong? The server knows only the path inside the container.
2. Why is there no other route? A security rule removed paths in remote mode. Nothing replaced them.
3. Why was nothing added? The project treated "artifact delivery" as a resource read. A resource read depends on the host.
4. Why is it hard to add? The server has no storage interface that can make a download link.
5. **Root cause:** RC-D (storage tied to the local file system) and RC-E (unfinished delivery plan; `REMOTE_DEPLOYMENT.md` lists signed downloads as future work).

**Design reason.** Hiding server paths is correct for security. MCP resources are the native way to give data to a host.

**Assumption challenged.** "The host will give the user the binary resource." This must be tested on each target host.

**Secondary effects.** The team can add a download endpoint later, with weak controls, to solve a support problem. A secure design now prevents that.

### PRB-07 Revisions rewrite the whole deck and ignore user edits

**Observed behavior.** To change one slide, the model reads the full IR, writes the full IR again, validates it, and renders it. The server does not check whether the other slides stayed the same. Edits that the user made in PowerPoint are not known to the server.

**Evidence.**

- [C] `render_presentation` takes the full IR. No patch or slide-level operation exists.
- [C] The prompt says "preserving unaffected slides ... wherever practical". No tool checks this.
- [M] The PPTX has no marker that links a shape or slide to an IR slide ID or hash (P3).
- [C] AWS path: `lambda_api` raises `version_number` before the job runs. `bedrock_planner` reads `deck-v{n-1}.json`. If version `n-1` failed, that file does not exist. The next revision then fails. The path has no `expected_base_version` check, and it accepts a second job when the first job still runs.
- [C] The older local API does not revise a deck. It adds the text "Local revision request: ..." to the notes of the last slide.

**Pain point.** The cost of a small change grows with the deck size. The model can change slides that it must leave alone. The user loses manual edits without notice.

**Root cause chain.**

1. Why must the model send the full IR? The only write operation is "render this IR".
2. Why is that the only operation? It makes versions simple and immutable.
3. Why does the server not know manual edits? The PPTX is a build output. No import path exists.
4. **Root cause:** RC-G. The IR is the only source of truth, and "editable" output has no path back.

**Design reason.** One rule is easy to reason about and to test. Immutable full-IR versions are easy to audit.

**Assumption challenged.** "Users change the deck only through the model." In practice, a teacher fixes a typo in PowerPoint and later asks the model for another change.

**Secondary effects.** Users stop trusting the revision flow. They either never edit in PowerPoint or never ask the model again.

### PRB-08 Capacity, concurrency, and state limits are implicit

**Observed behavior.** The system works for one user with small decks. Limits that protect it from other cases are missing.

**Evidence.**

- [M] No limit on slides. 2,000 slides render in 27 seconds and give a 2.9 MB file (P17). The schema says the maximum is 100.
- [E] The request limit is 5 MiB. About 75,983 minimal slides fit. At the measured rate, a render of that size takes more than 15 minutes.
- [I] Cloud Run runs with `--concurrency=1` and `--max-instances=1`. One long render blocks all other users until the timeout of 900 seconds.
- [M] `get_project` takes 26, 68, and 122 ms at 2, 6, and 12 versions. The cost is linear in the number of versions (P9).
- [C] `list_projects` reads every `project.json`.
- [C] The write lock is an in-process `RLock`. `_next_version_number` scans a folder. These work for one process. A file mount is not transactional.
- [C] The map of tenant services grows with each user and never shrinks.
- [C] No tool deletes a project. No retention rule exists. No quota exists.
- [C] The render runs inside the tool call. The tool does not return until the render ends.

**Pain point.** One user can block the service. Reads slow down with history. A user cannot delete data. An operator cannot see the load.

**Root cause chain.**

1. Why do reads slow down? The catalog recomputes hashes at each read.
2. Why is there no limit? No rule in the contract states one. The schema's maximum is not enforced.
3. Why only one instance? The storage is a file mount and the lock is in the process.
4. **Root cause:** RC-D. The state is in files, and the protection is a process lock.

**Design reason.** Files need no database. The design runs from one Docker command. `REMOTE_DEPLOYMENT.md` states that the single-instance setup is a "safe single-instance beta boundary".

**Assumption challenged.** "One user at a time, small decks, short renders." Previews and equation rendering will make renders slow. Many users will make the lock a bottleneck.

**Secondary effects.** Any new feature that needs more CPU or time will hit the same wall. A single failed render can delay all users.

### PRB-09 Two products in one repository, and documents disagree with code

**Observed behavior.** The repository holds the MCP server, a local web API, a Next.js frontend, and an AWS stack. They share a renderer but have separate validators, stores, and documents.

**Evidence.** Appendix C lists each disagreement. Main points:

- [C] Three validators: `models/`, `validation/`, and `backend/validation_helper`. Only the last repairs model mistakes.
- [C] The older local API stores projects in `local-data/projects`. Its `/api/compile` route makes a 12-character ID, not the `proj_` + 24 characters format that the MCP service requires.
- [C] The older local API "revision" adds text to notes. It does not revise.
- [C] The AWS API takes `user_id` from the request body when no JWT is present, and falls back to `local-development`. `AWS_DEPLOYMENT.md` lists this as a gate before public use.
- [C] The string `0.3.1` is set by hand in 7 files.
- [C] `AWS_DEPLOYMENT.md` contains a personal local path (`C:\Users\Animesh Wani\OneDrive\...`).
- [C] 8 of 26 tests cover AWS-era code. These tests protect a path that the current product does not use.

**Pain point.** A contributor fixes a bug in one copy and misses the other. The security review covers more code than the product needs. A reader of the documents cannot tell which surface is current.

**Root cause chain.**

1. Why do the documents disagree? They describe different stages of the product.
2. Why were old surfaces kept? The change was made without a step to retire or freeze them (D14).
3. **Root cause:** RC-E. The change is not finished.

**Design reason.** Keeping older work running is a safe choice during a change.

**Assumption challenged.** "The AWS application is still needed." The owner must confirm this. All options in ENH-09 depend on the answer.

**Secondary effects.** A new feature can need three implementations. A security finding in an unused path costs time to triage.

### PRB-10 Test and support gaps

**Observed behavior.** The test base is small. The server has no logs. The errors have no stable codes.

**Evidence.**

- [C] 26 tests, one fixture deck, no edge tests (Section 7.3).
- [C] `grep` finds no `logging`, `structlog`, `opentelemetry`, or `metrics` in `compiler/`.
- [C] The validator returns one code, `invalid-ir`, for all constructor errors.
- [C] CI has no lint, type check, coverage gate, dependency audit, or image scan. The container job builds the image but does not run it.
- [C] Python dependencies use ranges and no lock file.

**Pain point.** Support cannot find the cause of a failure. Developers cannot change the renderer with confidence. Nobody can measure how often models write invalid IR.

**Root cause chain.**

1. Why so few tests? The product grew fast. The three commits are dated on one day.
2. Why no logs? The repository does not record the reason [I]. One likely reason is that stdio mode uses stdout for protocol data, so the code avoids all output.
3. **Root cause:** Features grew faster than the verification and support tools. This is a mix of RC-A to RC-E.

**Design reason.** Speed to a first release.

**Assumption challenged.** "The example deck is enough to prove the renderer."

**Secondary effects.** Each enhancement in this document can break existing behavior without a signal.

---

## 9. Root causes across problems

### 9.1 Mapping

| Root cause | PRB-01 | PRB-02 | PRB-03 | PRB-04 | PRB-05 | PRB-06 | PRB-07 | PRB-08 | PRB-09 | PRB-10 |
|---|---|---|---|---|---|---|---|---|---|---|
| RC-A Implicit contract | X | X | X | | | | | | | X |
| RC-B Validation as a side effect | | X | X | | | | | | | X |
| RC-C Blind pipeline | X | | | | | | | | | X |
| RC-D Files and a process lock | | | | | | X | | X | | X |
| RC-E Unfinished change | | | | | X | X | | | X | X |
| RC-F Slide as a drawing | | | | X | | | | | | |
| RC-G IR is the only source of truth | | | | | | | X | | | |

### 9.2 What each root cause means for the design

**RC-A: The contract is implicit.** A contract is the full statement of what input is valid and what output follows. Here, the schema, the constructors, and the renderer each hold part of it. The fix is one source. A model-facing schema, the validator, and a table of slide capacities must come from the same definition.

**RC-B: Validation is a side effect.** A validator is a function that returns a list of problems. Here, it is an exception inside a constructor. The fix is a validator that collects all issues with a slide ID and a path.

**RC-C: The pipeline is blind.** The server makes a file and never looks at it. The model never sees it. The fix has two layers. The first layer is a cheap check of the numbers, such as text length and capacity. The second layer is a real image of each slide for the model and the user.

**RC-D: State in files with a process lock.** This is a good start. It does not work for many users or instances. The fix is a storage interface with a file implementation first, and an object-store and database implementation later.

**RC-E: The change is not finished.** The product moved to MCP. Old code, documents, and tools remain. The fix is a decision by the owner, then a freeze or removal of what is not needed.

**RC-F: A slide as a drawing.** The renderer places shapes. PowerPoint expects layouts, placeholders, fields, and a theme. The fix is a template-based renderer. It uses the structure of PowerPoint.

**RC-G: One-way flow.** The IR flows into the PPTX. Nothing flows back. The fix is slide-level operations, provenance data in the PPTX, and later an import tool.

### 9.3 Why fixing symptoms is not enough

- A longer list of warnings (PRB-01) does not help if the contract is still implicit (RC-A). The list will drift again.
- A repair layer, as in the AWS path, hides model mistakes. It also changes the content of the user. This is the reason D2 chose strict errors. Keep this choice. Improve the report, not the repair.
- A download endpoint (PRB-06) added without a storage interface will tie the server to one cloud vendor.
- A second renderer for templates (PRB-04) without version tags in the manifest will make old versions impossible to reproduce.

---

## 10. Solution options and trade-offs

For each cluster of problems, this section lists the options, compares them, and states the choice and the reason. The author rates each option as Low, Medium, or High on the points that matter for that cluster. A rating is a judgment, not a measurement.

### 10.1 Cluster A: text fit and visual feedback (PRB-01)

| Option | Description | Strengths | Weaknesses |
|---|---|---|---|
| A1 | Put character and item budgets in the contract | Deterministic. Cheap. The model can obey a number. | Coarse. A budget is too tight for narrow text and too loose for wide text. |
| A2 | Estimate text size with font metrics | More exact than counts. Fast. Deterministic if the font file is bundled. | The bundled font differs from `Aptos`. Some false alarms and misses. |
| A3 | Use the autofit setting of PowerPoint | No new check in the server. | PowerPoint and LibreOffice may apply shrink only when text is edited [I]. Not deterministic across applications. |
| A4 | Render slides to images with LibreOffice and inspect them | Closest to what the user sees. Also gives a preview. | Heavy. Slow. Needs an asynchronous design. Fonts differ from PowerPoint. More attack surface. |
| A5 | Do nothing. Rely on prompts. | No cost. | Does not work (PRB-01 evidence). |

**Choice:** A1 and A2 first. A4 later as an optional preview in a separate worker.

**Reason.** A1 and A2 keep the product deterministic and fast. They give the model a clear number and a slide ID. A4 gives the best truth, but its result depends on fonts and on the host system. For this reason, A4 must advise, and not decide if a deck is valid. A3 is not deterministic and is rejected as the main method.

### 10.2 Cluster B: validation design (PRB-02, PRB-03)

| Option | Description | Strengths | Weaknesses |
|---|---|---|---|
| B1 | Keep the constructors. Run each slide in its own `try` block and collect all errors. | Small change. Same behavior with a better report. | Still two sources of truth. |
| B2 | Add a JSON Schema library. Run the schema first. | Uses an existing standard. | Two sources remain. Schema messages are hard for a model to read. |
| B3 | One typed model (Pydantic) that makes the schema, the validation, and the capacity table | One source. All errors with paths. Pydantic is already installed [C]. | Rewrite of the models. Error text needs work. Stricter rules can lower first-pass success. |
| B4 | Repair model mistakes automatically, as the AWS path does | Fewer failed decks. | Changes user content with no notice. Hides prompt problems. |

**Choice:** B1 in Phase 1. B3 in Phase 2. Never B4 in the MCP path. Add a `suggestion` field in the error so that the model can repair the IR itself.

**Reason.** B1 fixes the worst symptom (one error at a time) at a low cost. B3 removes the root cause (RC-A, RC-B). B4 contradicts D2. A repair done by the server is a hidden edit. A suggestion lets the model decide.

### 10.3 Cluster C: structure of the PowerPoint file (PRB-04)

| Option | Description | Strengths | Weaknesses |
|---|---|---|---|
| C1 | Keep the Blank layout. Add real bullets, number fields, alt text, language, and core properties. | Low effort. Fixes the worst accessibility gaps. | Theme and template changes still do not work. |
| C2 | Ship a default template with master, theme, layouts, and placeholders | Real editability. Theme change works. Base for C3. | A binary file in the repository. Authoring effort. Needs a renderer version. |
| C3 | Accept a user template and map its layouts to slide types | Large value for institutions. | Mapping rules. Security checks on uploads. Many edge cases. |
| C4 | Use another library or a .NET service for PPTX | Possibly richer control. | New runtime. Cost and license. Large change. |

**Choice:** C1, then C2, then C3. Each step ships on its own.

**Reason.** C1 gives value at once with little risk. C2 sets the base that C3 needs: a mapping from slide type to layout. C3 is a main differentiator against a host that makes plain files. C4 is too large for the gain.

### 10.4 Cluster D: delivery of files (PRB-06)

| Option | Description | Strengths | Weaknesses |
|---|---|---|---|
| D1 | Keep resource reads only | No change. | Depends on the host. |
| D2 | Local: map the container path to the host path through an environment variable | Small change. Fixes the main Docker case. | The user must set one more value. |
| D3 | Remote: tool that returns a short-lived signed URL from object storage | Standard. Uses no server bandwidth. | Needs an object-store API, not a file mount. Link leak risk. |
| D4 | Remote: download route in the server with a signed token | Independent of the cloud vendor. | Uses the single instance. A download blocks a render while concurrency is 1. |
| D5 | MCP Apps: show a download button in the chat | Best user experience. | Depends on host support, which is still new [X]. |

**Choice:** D2 now. D3 behind a storage interface. D5 later as an extra. Keep D1 as the fallback.

**Reason.** D2 fixes the documented path first. D3 is the standard approach, and it also solves the file mount problem (PRB-08). D4 only makes sense after the service scales out. D5 depends on host adoption, so it cannot be the only way.

### 10.5 Cluster E: revisions (PRB-07)

| Option | Description | Strengths | Weaknesses |
|---|---|---|---|
| E1 | Full IR for each render (today) | Simple. | High token cost. Drift risk. |
| E2 | JSON Patch on the IR | Exact. A known standard. | Index-based paths break when slides move. Hard for a model to write. |
| E3 | Slide operations by slide ID, with a base-version check | Small requests. Meaningful. Stable IDs. Unchanged slides can be proven unchanged. | More tools. Rules for conflicts. |
| E4 | Import the edited PPTX back into the IR | Closes the loop with user edits. | Lossy. Hard. Needs provenance data. |

**Choice:** E3 in Phase 3, with provenance tags and a version diff in Phase 2. E4 as a limited import in the long term.

**Reason.** E3 reduces cost and risk for the common case (change one or two slides). It uses IDs that already exist in the IR. E2 adds fragile paths. E4 is the only way to respect manual edits, but it is large. Provenance tags prepare E4 at a small cost.

### 10.6 Cluster F: state and scale (PRB-08)

| Option | Description | Strengths | Weaknesses |
|---|---|---|---|
| F1 | Keep files. Add hard limits, cached hashes, and an index. | Small. Keeps local-first. | Does not allow multiple instances. |
| F2 | Storage and metadata interfaces. Files by default. Object store and database later. | Allows many instances. Allows signed links. | More code. Two implementations to test. |
| F3 | Asynchronous jobs. The tool returns a task handle. | Long renders do not block. Fits previews. | Complex. The MCP task feature is experimental [X]. |
| F4 | Rewrite as a queue-based service with a database | Full scale. | Too early. High cost. |

**Choice:** F1 now. F2 when a trigger occurs. F3 when a trigger occurs.

**Triggers:**

- Move to F2 when the service needs a second instance, or when signed links need object storage.
- Move to F3 when the p95 render time exceeds 10 seconds, or when preview or equation rendering ships.

**Reason.** The limits in F1 remove the worst risks (PRB-08) now. F2 and F3 add cost that only pays off with real load. Triggers prevent early work and late surprises.

### 10.7 Cluster G: repository scope (PRB-09)

| Option | Description | Strengths | Weaknesses |
|---|---|---|---|
| G1 | Keep the status quo | No work. | Problems continue. |
| G2 | Freeze the older surfaces. Mark them as legacy. Stop shipping them in the MCP image. | Reversible. Fast. | Does not remove duplication. |
| G3 | Extract a core package used by all surfaces | One source of truth. | Packaging work, mainly for Lambda. |
| G4 | Delete the older surfaces | Smallest code base. | Loses work the owner may value. |

**Choice:** G2 now. Then G3 or G4 after the owner decision (Q1 in Section 15).

**Reason.** G2 is cheap and reversible. The choice between G3 and G4 depends on facts that only the owner knows. In both cases, the end state has one validator.

### 10.8 Cluster H: tool chain and equations (PRB-05)

| Option | Description | Strengths | Weaknesses |
|---|---|---|---|
| H1 | Remove the unused tools and packages | Smaller image. Fewer updates. Honest documents. | Must add them again for H2 or H3. |
| H2 | Render equations with TeX and `dvisvgm`, and insert images | Faithful look. | Images are not editable. TeX adds run-time and security cost. |
| H3 | Convert LaTeX to native Office Math (OMML) | Editable in PowerPoint. Fits the product claim. | Library maturity is unknown [I]. PowerPoint behavior needs tests. |
| H4 | Two images: a slim server and a heavy render worker | Isolates risk. Keeps the server small. | More deployment parts. |

**Choice:** H1 now, unless the owner commits to H2 or H3 in the next release. H3 is the target, with H2 as the fallback in a worker (H4).

**Reason.** Unused tools have a cost and no value. Native equations keep the "editable" promise. A spike must confirm that H3 is feasible before the team commits.

---

## 11. Enhancement portfolio

Each enhancement has a fixed structure. Sizes are relative: S is small, M is medium, L is large. The sizes are not time estimates.

### ENH-01 Honest contract and complete validation

**Addresses:** PRB-02, PRB-03. **Root causes:** RC-A, RC-B. **Size:** S to M.

**Goal.** "Valid" means "the renderer will draw this deck as written". The validator reports every problem at once.

**Short term (Phase 1):**

1. Check each slide on its own. Return all errors in one call.
2. Give each issue a stable `code`, a `severity`, a `slide_id`, a JSON Pointer `path`, a `message`, and a `suggestion`.
3. Report unknown fields. Use the nearest valid name as the suggestion (for example `speaker_notes` gives "Use `notes`").
4. Make capacity part of the contract. If content cannot be drawn, return an error. Do not drop it.
5. Move the render-time checks into the validator. These checks are aspect ratio, non-finite numbers, geometry, and the fit estimate from ENH-02.
6. Catch every exception type in `validate`. Return a coded error with a request ID. Never raise an unhandled exception.
7. Add `schema_version` to the IR and to the manifest.
8. Add a resource `lectureforge://limits`. The renderer and the resource read the same constants.
9. Correct the messages found in P18 (string slide count, invalid ID).

**Deprecation path.** Unknown fields return a warning in release 0.4 and an error in release 0.5. The warning states that the field will be dropped. This gives hosts one release to adapt.

Example of the new response:

```json
{
  "valid": false,
  "schema_version": 1,
  "errors": [
    {
      "code": "capacity-exceeded",
      "severity": "error",
      "slide_id": "slide_012",
      "path": "/slides/11/bullets",
      "message": "A summary slide shows at most 4 items. This slide has 6.",
      "suggestion": "Remove 2 items or split the slide."
    }
  ],
  "warnings": [
    {
      "code": "unknown-field",
      "severity": "warning",
      "slide_id": "slide_002",
      "path": "/slides/1/speaker_notes",
      "message": "The field 'speaker_notes' is not in the schema. The server drops it.",
      "suggestion": "Use 'notes'."
    }
  ],
  "limits_uri": "lectureforge://limits"
}
```

**Long term:**

- Build one typed model (option B3) that produces the JSON schema, the validator, and the capacity table.
- Publish a deprecation policy for schema versions.
- Publish a conformance suite: a set of IR inputs and the expected result. Other tools can then check that they follow the IR.

**Acceptance criteria:**

- AC-1. A deck with 3 independent errors returns 3 errors in one call.
- AC-2. Each issue in a slide has `code`, `path`, and `slide_id`.
- AC-3. In a generated test of at least 10,000 inputs, no deck that passes `validate` fails in `render`.
- AC-4. Probes P4, P6, P11, and P19 return an issue.
- AC-5. No input in the fuzz corpus (including the P18 cases) raises an unhandled exception.
- AC-6. The JSON schema and the Python validator agree on the corpus.

**Risks and side effects.**

- Stricter checks lower the first-pass success rate. Measure the rate with ENH-10 before and after.
- A longer error list can confuse a model. Limit the list to 25 issues and sort by severity.

**Dependencies:** none. ENH-02 adds the fit checks later.

### ENH-02 Fit engine and layout grid

**Addresses:** PRB-01 and the 4:3 defect in PRB-03. **Root causes:** RC-A, RC-C. **Size:** M.

**Goal.** The server knows when text does not fit, and it says which slide and which box.

**Short term (Phase 1 and 2):**

1. Write the layout in fractions of the slide width and height. The 4:3 option then works. Add tests for both ratios.
2. Bundle an open font with similar metrics. Measure text with Pillow, which `python-pptx` already needs [C]. The match of the open font to `Aptos` must be checked in a spike [I].
3. Estimate lines and height for each text box. Return `text-overflow-risk` (above 90 percent of the box) and `text-overflow` (above 100 percent).
4. Define the rules for each slide type in one table: box size, font size, minimum font size, maximum items.
5. Choose the text color by contrast. Make the default theme pass 4.5:1 for normal text and 3:1 for large text. Return `low-contrast` for a user theme that fails.
6. Let the title box hold two lines, or reduce its font size by a fixed rule.

**Long term:**

- Use a small constraint-based layout. Each slide type has regions. The engine picks the largest font size that fits, down to a minimum.
- Calibrate the estimator against real renders from ENH-03. Track the miss rate and the false-alarm rate for each release.
- Share the layout rules with the template layouts in ENH-04.

**Acceptance criteria:**

- AC-1. The stress deck of P5 returns an error that names the slide and the box.
- AC-2. The example deck renders in 4:3 and passes the geometry check.
- AC-3. On a labeled sample of 200 slides, the estimator finds at least 90 percent of real overflows, with at most 10 percent false alarms. These targets are proposals. Set final values after the first measurement.
- AC-4. All default text and background pairs pass the contrast thresholds.

**Risks and side effects.**

- A false alarm makes the model cut text that fits. Use warnings below 100 percent and keep thresholds in the limits resource.
- A font mismatch gives wrong estimates. Calibrate, and say in the response that the value is an estimate.

**Dependencies:** ENH-01 for the report format.

### ENH-03 Visual preview

**Addresses:** PRB-01 (truth), PRB-04 (check). **Root cause:** RC-C. **Size:** L.

**Goal.** The model and the user can see the slides before they open the file.

**Short term (spike in Phase 2):**

1. In a container, convert a PPTX to PDF and then to PNG with LibreOffice.
2. Measure time, memory, and fidelity on 10 sample decks. Compare with PowerPoint output.
3. Record which fonts LibreOffice replaces.

**Mid term (Phase 3):**

- Add a tool `preview_presentation(project_id, version, slides)`. It returns PNG images as MCP image content, or a contact sheet.
- Run it as an asynchronous task in a separate heavy image. Cache the result by the hash of the version.
- Flag any font replacement in the result, so that the model does not trust a wrong preview.

**Long term:**

- Run automatic visual checks (text outside a box, overlap) on the image. Feed the results back into validation.
- Compare two versions side by side.
- Add a slide viewer and a reorder control in the chat with an MCP Apps view. See the [MCP Apps announcement](https://blog.modelcontextprotocol.io/posts/2026-01-26-mcp-apps/) and the [Python SDK page](https://py.sdk.modelcontextprotocol.io/api/mcp/server/apps/).

**Acceptance criteria:**

- AC-1. The spike gives a written decision: go, no go, or go with limits.
- AC-2. A preview of the 12-slide example finishes within a time limit that the spike sets.
- AC-3. A preview never blocks `validate_presentation` or `render_presentation`.
- AC-4. A preview that used a replaced font says so.

**Risks and side effects.**

- LibreOffice is a large program with its own security record [I]. Run it in a separate image, as a non-root user, without network access, with CPU, memory, and time limits.
- The preview can differ from PowerPoint. Treat it as advice, not as proof.

**Dependencies:** ENH-08 (asynchronous design), ENH-09 (image split).

### ENH-04 Structured PowerPoint output

**Addresses:** PRB-04. **Root cause:** RC-F. **Size:** Stage 1 S, Stage 2 L, Stage 3 L.

**Goal.** The file behaves like a normal PowerPoint document that a teacher can edit, restyle, and present with accessible tools.

**Stage 1: quick wins (Phase 2).**

1. Draw real bullets with the bullet property, not typed characters.
2. Use slide number and footer fields, not typed text.
3. Add alt text to charts and to shapes that carry meaning. Mark decorative shapes as decorative.
4. Set the `lang` attribute from `presentation.language`.
5. Fill the core properties: title, subject, and a configurable author.
6. Give each shape a meaningful name, and include the slide ID. ENH-07 uses these names.
7. Put the slide title first in the reading order.
8. Record `renderer_version`, `python_pptx_version`, `schema_version`, and `ir_sha256` in the manifest.

**Stage 2: default template (Phase 3).**

1. Make a template file with a master, a theme, and layouts for the slide types. Use real placeholders.
2. Fill the placeholders from the renderer. Use theme colors and theme fonts. A change of theme in PowerPoint then changes all slides.
3. Add a renderer profile field. New versions use `template_v2`. Old versions keep `legacy_v1` and their manifest.
4. Add a script or test that checks the structure of the template. This keeps the binary file reviewable.

**Stage 3: user templates (Phase 3 and later).**

1. Accept a user PPTX. Map layout names to slide types. Produce a mapping report.
2. Use a fallback layout when a mapped layout is missing, and say so in the report.
3. Check the upload: size limit, file type, external links, and embedded objects [I]. Do not open links.
4. Keep the user template in the version, so that the version stays reproducible.

**Long term:**

- Produce an accessibility report (`accessibility.json`) for each version: title, alt text, contrast, reading order, and language. State the standard used (Section 15, Q5).
- Support right-to-left and Chinese, Japanese, and Korean text through the `language` field and font fallbacks.

**Acceptance criteria:**

- Stage 1. XML tests find bullet elements, number fields, alt text on charts, and `lang` attributes. PowerPoint's accessibility checker reports no missing slide titles. This last check is manual.
- Stage 2. In PowerPoint, a change of the theme color changes every slide. A test confirms the template structure.
- Stage 3. Five sample college templates render with a correct mapping report.

**Risks and side effects.**

- `python-pptx` cannot create layouts from nothing [I]. Author the template in PowerPoint and commit it.
- A new renderer changes how old content looks. Keep profiles and record them in the manifest.
- PowerPoint, Keynote, Google Slides, and LibreOffice treat some features in different ways. Keep a compatibility matrix.
- `Aptos` is a Microsoft font. It can be missing on the user machine [I]. Choose a default font stack with a safe fallback. Check the license before you bundle any font.

**Dependencies:** ENH-02 (grid), ENH-10 (golden tests).

### ENH-05 Equation pipeline

**Addresses:** PRB-05. **Root cause:** RC-E. **Size:** L.

**Goal.** Every equation looks correct on the slide, and a teacher can edit it.

**Short term (Phase 1):**

1. Make the decision in H1: remove the unused tools, or commit to use them.
2. Stop silent raw output. When the converter finds a command that it does not know, return a warning `equation-fallback` and name the command. Show the formula as plain LaTeX source in a clearly styled box.
3. Add alt text with the LaTeX source to every equation.

**Mid term (spike, then Phase 3):**

1. Build a test set of at least 100 equations from real lectures: calculus, linear algebra, probability, physics, and chemistry.
2. Test LaTeX to Office Math (OMML) with open libraries. Check the license of each library. Do not copy a Microsoft conversion file that has a restrictive license [I].
3. Open the generated files in PowerPoint and LibreOffice. Check that the equations stay editable.
4. Build a fallback: TeX to SVG or PNG in a render worker, with alt text.

**Long term:** support chemistry notation, code blocks, and diagrams from a text description (for example Graphviz).

**Acceptance criteria:**

- AC-1. On the test set, at least 95 percent of the equations render with no raw command. This is a proposed target.
- AC-2. Each equation has alt text.
- AC-3. An unsupported command always returns a warning with the command name.

**Risks and side effects.**

- OMML libraries can be immature [I].
- TeX runs code. Use `-no-shell-escape`, a fixed package list, a time limit, and no network.
- A larger tool chain gives a larger image. Use a separate worker (H4).

**Dependencies:** ENH-09 (decision), ENH-03 (worker image, if images are used).

### ENH-06 Reliable file delivery

**Addresses:** PRB-06. **Root causes:** RC-D, RC-E. **Size:** S for local, M for remote.

**Goal.** The user always knows where the file is and can open it in one step.

**Short term (Phase 1, local):**

1. Add an environment variable `LECTUREFORGE_HOST_DATA_DIR`. In the Docker command, set it to the host folder. The server then returns `host_path`.
2. If the variable is not set, do not return a container path. Return `relative_path` and the text "Open the data folder that you mounted."
3. Rewrite step 6 of the README. Add a Linux and macOS example. A bind mount for user ID 10001 needs the right folder owner or the `--user` option [C].
4. Make the ZIP deterministic with fixed timestamps. Pin the version in the bundle README: "Install `lectureforge==<version>`". Remove the word "reproducible" unless a test proves it.

**Mid term (Phase 2, remote):**

1. Add the `ArtifactStore` interface (ENH-08). Add an object-store implementation.
2. Add a tool `get_download_link(project_id, version, artifact, ttl_seconds)`. The default life is 10 minutes. The maximum is 1 hour.
3. Write an audit entry for each link. Apply a limit for each user.
4. Never put a user name or token in the URL.

**Long term:** add a download and preview view through MCP Apps. Add export to LMS and to customer-owned buckets.

**Acceptance criteria:**

- AC-1. On Windows and on Linux, the path in the response opens the file on the host.
- AC-2. A remote link works in a browser with no credentials. It fails after it expires.
- AC-3. A link request appears in the audit log with the request ID.
- AC-4. Two renders of the same IR give the same ZIP hash.

**Risks and side effects.**

- A leaked link gives access until it expires. Keep the life short, log each link, and offer single use later.
- Signing a link needs credentials that can sign. Give the runtime account the minimum role.
- A host can fail to show links to the user [I]. Keep the resource read as a fallback.

**Dependencies:** ENH-08 (interface), a host test (Q2).

### ENH-07 Slide-level revision and provenance

**Addresses:** PRB-07. **Root cause:** RC-G. **Size:** M for operations, L for import.

**Goal.** A small change costs a small request. Unchanged slides stay unchanged. The system knows when a user edited a slide by hand.

**Short term (Phase 2):**

1. Write provenance into the PPTX: project ID, version, `ir_sha256`, and a hash for each slide. Use shape names and document properties from ENH-04.
2. Add a tool `diff_versions(project_id, from_version, to_version)`. It lists added, removed, and changed slides by ID and by field.
3. Return a diff against the base version in every render response.
4. Fix the AWS-path defect if the path stays: take the base from `current_version`, not from `n-1`. Add an `expected_base_version` check.

**Mid term (Phase 3):**

1. Add a tool `revise_slides(project_id, expected_base_version, operations, dry_run)`. The operations are `insert_after`, `replace`, `delete`, `move`, and `set_theme`. Each uses a slide ID.
2. The server applies the operations to the base IR. It validates the whole IR and renders a new version.
3. The response includes the diff. It also states that all untouched slides have the same hash as in the base.
4. Update the prompt `revise_presentation` to prefer this tool.

**Long term:**

- Add `import_edited_presentation(project_id, pptx)`. It reads the shape names, finds slides that the user changed, and proposes an IR change for the user to accept.
- Do a three-way merge of the base IR, the edited PPTX, and the new model change.
- Mark slides that cannot be imported (new shapes, images) as locked, and keep them as they are.

**Acceptance criteria:**

- AC-1. A change to one slide of a 12-slide deck uses at most 15 percent of the output tokens of a full IR. Measure with the evaluation harness. This target is a proposal.
- AC-2. All untouched slides have the same hash before and after.
- AC-3. A base-version conflict returns a clear error with the current version.
- AC-4. `dry_run` writes nothing.

**Risks and side effects.**

- More tools mean more for a model to learn. Keep the descriptions short and add one example for each.
- Operations can be in a wrong order. Apply them in the order given, and reject duplicates.
- Import can be wrong when a user edits many things. Show a plan first and never apply it without consent.

**Dependencies:** ENH-01 (stable IDs and error codes), ENH-04 Stage 1 (shape names).

### ENH-08 Limits, state, and scale

**Addresses:** PRB-08. **Root cause:** RC-D. **Size:** M (Phase 1), L (later).

**Goal.** The service stays healthy under misuse and growth, and the team can add instances when needed.

**Phase 1 (limits and quick wins):**

1. Enforce a maximum of 100 slides, as the schema says. Add limits for text length, total IR size, versions for each project, and projects for each user. Set the final values from data and make them configurable.
2. Use the hashes in the manifest. Do not hash files again at each read. Store the hash of the PPTX and the ZIP once.
3. Keep an index file for each user. `list_projects` reads the index, not all folders.
4. Limit the size of the map of tenant services (LRU).
5. Stop long renders after a time limit. Run the render in a worker process so that the server can stop it [I].
6. Add `delete_version` and `delete_project`. Add a retention setting.
7. Return a clear "busy" error with a retry hint when the service cannot accept work.

**Phase 2 (storage interfaces):**

1. Define `ArtifactStore` and `MetadataStore`. The default is the local file system.
2. Add an object-store implementation and a database implementation.
3. Replace the process lock with a version check in the metadata store. Two instances then cannot make the same version.
4. Add quotas and rate limits for each user.

**Phase 3 (asynchronous work):**

1. Make `render_presentation` start a task and return a handle for long jobs. Use the MCP task feature when it leaves the experimental state ([specification](https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks)). Keep the direct path for small decks.
2. Add a worker pool and a queue. Share capacity fairly between users.

**Triggers:** see Section 10.6.

**Acceptance criteria:**

- AC-1. A request with 2,000 slides returns `limit-exceeded` before any render work.
- AC-2. `get_project` takes at most 30 ms with 100 versions. This target is a proposal.
- AC-3. In a test with 100 parallel renders into one project on two instances, all versions are unique and no write is lost (Phase 2).
- AC-4. After `delete_project`, no file of the project remains in the store.

**Risks and side effects.**

- A limit can reject a real large deck. Choose values from data, and show them in `lectureforge://limits`.
- A worker process adds complexity. Test stop and clean-up paths.
- A database adds an operations cost. Use it only after a trigger.

**Dependencies:** ENH-06 (the storage interface is shared).

### ENH-09 Repository scope and one source of truth

**Addresses:** PRB-05 (part), PRB-09. **Root cause:** RC-E. **Size:** S to M.

**Goal.** One product, one validator, one version number, and documents that match the code.

**Phase 1:**

1. Ask the owner for the decision in Q1.
2. Mark S2 and S3 as legacy at the top of their documents. Stop copying them into the MCP image. `Dockerfile.mcp` copies the whole `compiler/` folder, which includes `server.py`, `worker.py`, and `planner.py` [C].
3. Remove unused Python packages (`numpy`, `matplotlib`, `graphviz`, `CairoSVG`). Make `boto3` an optional extra. Remove the unused system packages, unless ENH-05 commits to them in the next release.
4. Set the version in one place. Let `pyproject.toml` read `compiler/__init__.py`. Let documents and workflows use the tag.
5. Fix the document errors in Appendix C. Remove the personal path in `AWS_DEPLOYMENT.md`.
6. Move the unreachable error rules of `validate_content` into the new validator (ENH-01).
7. Decide whether to publish a public image and a PyPI package (Q4). If the package is published, add a Docker-free install (`uvx` or `pipx`) to the README.

**Phase 2 and 3:**

- If S3 stays, extract `lectureforge-core` and use it in the Lambda functions and the worker. Delete `validation_helper`.
- If S3 goes, tag the last commit that has it, for example `aws-legacy-0.2`. Then delete the folders and the infrastructure files.
- Publish the package with build provenance and a software bill of materials.

**Acceptance criteria:**

- AC-1. A test finds one definition of each validation rule.
- AC-2. The version appears in one source file. A CI check fails if another file differs.
- AC-3. The image size and the number of installed packages are lower than the baseline. Measure both before and after.
- AC-4. A link checker passes for all documents.

**Risks and side effects.**

- The owner can still need the AWS path. The tag and archive reduce this risk.
- Lambda cannot import from `compiler/` today, because it packages `../backend`. A shared package needs a layer or a copy step.

**Dependencies:** the owner decision (Q1).

### ENH-10 Quality gates and evaluation

**Addresses:** PRB-10 and the risk of every other enhancement. **Size:** M.

**Goal.** The team can change the renderer and the validator and know at once if a behavior broke.

**Phase 1:**

1. Turn the probes of Appendix A into permanent tests. Write P4, P6, P11, P12, P18, and P19 first as "known failure" tests. Change them to normal tests when ENH-01 lands.
2. Add golden tests: each slide type with content sizes (normal, long, extreme, empty lists) in both aspect ratios. Assert the XML structure. Keep a few exact hash checks, because the PPTX is deterministic (P2). Pin `python-pptx`, and update the hashes on purpose when it changes.
3. Add a parity test: generated IR must give the same outcome in `validate` and `render`.
4. Add a schema agreement test on a shared corpus.
5. Move the AWS-era model deviations into shared fixtures. The deviations are theme as string, content as string, and chart aliases. The MCP validator tests use the fixtures.
6. Extend CI with `ruff`, a type checker, `pip-audit`, and an image scan. Add a coverage report with a gate at the first measured value. Add a job that runs the built container. The job calls `/health`, `list_tools`, `validate`, and `render`.
7. Add a lock file with hashes. Test on Python 3.11, 3.12, and 3.13. The probes ran the compile path on 3.14 without problems [M].

**Phase 2:**

- Build an evaluation harness: 50 to 100 prompts (topic, audience, size) run on 2 or 3 models and hosts. Measure first-pass validation success, validate calls for each deck, render success, overflow warnings for each deck, and time to deck. Run it for each release and keep the results.

**Phase 3:**

- Add visual regression with ENH-03.
- Add a compatibility matrix: PowerPoint desktop, PowerPoint web, Keynote, Google Slides, and LibreOffice.

**Acceptance criteria:**

- AC-1. CI fails when `validate` and `render` disagree on any generated input.
- AC-2. The coverage value is recorded and does not fall.
- AC-3. The evaluation report exists for each release.
- AC-4. A container smoke test runs on each pull request.

**Risks and side effects.**

- Model-in-the-loop tests are not stable. Run them outside the merge gate and track trends.
- Golden files change often at first. Use structure assertions for most cases.

**Dependencies:** none. All other enhancements depend on this one for safety.

### ENH-11 Supportability and observability

**Addresses:** PRB-10 and the support gaps of Section 7.4. **Size:** S to M.

**Goal.** Support finds the cause of a failure in minutes.

**Phase 1:**

1. Add structured logs (JSON lines) to **stderr**. In stdio mode, stdout belongs to the protocol. Test that no log line goes to stdout.
2. Create a request ID for each tool call. Put it in each response and each error.
3. Log the tool, the duration, the result, the error code, and a short hash of the tenant. Do not log IR text, user names, or tokens.
4. Publish an error code catalog in `docs/ERRORS.md`: code, cause, and fix. A test checks that each code in the code base has an entry.
5. Add a tool or resource `get_server_info`: version, schema version, renderer profile, limits, and features that exist (preview, equations).
6. Write a troubleshooting guide for the top 10 tickets of Section 7.4.

**Phase 2:**

- Add metrics: tool calls, errors by code, render time, deck size, and number of versions. Add dashboards and alerts for error rate, p95 time, and the rate of 401 answers.
- Add an audit log for downloads and deletes.
- Add a separate `/ready` check.

**Phase 3:**

- Offer opt-in, anonymous counts of validation error codes. Use them to improve the schema and the prompts. Keep this off by default.

**Acceptance criteria:**

- AC-1. With a request ID, support finds the outcome with one search.
- AC-2. Each error has a code that exists in the catalog.
- AC-3. No log line holds IR text or a token. A test checks this.

**Risks and side effects.**

- Logs can hold private data. Use an allow list of fields, not a block list.
- A log line on stdout breaks the protocol. The test in step 1 prevents this.

**Dependencies:** none.

### ENH-12 Content model v2 and growth

**Addresses:** PRB-04 (visible citations), and long-term growth. **Size:** L, in steps.

**Goal.** The IR can describe the decks that teachers make, and can feed more output formats.

**Short term (Phase 2):**

1. Make `notes` the one name for speaker notes. Add a clear message for `speaker_notes` (ENH-01).
2. Show sources on the slide. Add a footer with the source IDs or short titles. Add an option for an automatic References slide.
3. Use `language` for the `lang` attribute and the font choice.

**Mid term (Phase 3):**

1. Add images with alt text. Accept an uploaded resource or a base64 value. Do not fetch a URL from the server by default, because this opens a server-side request risk.
2. Add tables, code blocks, callouts, and agenda slides.
3. Add more chart types (horizontal bar, stacked, pie, scatter), axis titles, data labels, and number formats.
4. Add more layouts for common types, for example a bullet slide with an image.

**Long term:**

- Publish the IR as an open, versioned standard with a conformance suite.
- Export the same IR to PDF, HTML, Google Slides, Keynote, and LMS packages.
- Add right-to-left and CJK support, quiz slides with answer keys, and diagrams from a text description.

**Acceptance criteria (for each new feature).** The schema, the capacity limits, the golden tests, and the accessibility checks all pass.

**Risks and side effects.**

- The schema can grow without limit. Add a feature only when evidence of need exists, and follow the version policy of ENH-01.
- Images raise copyright and privacy questions. Document the policy.

**Dependencies:** ENH-01, ENH-04.

---

## 12. Prioritization and roadmap

### 12.1 Prioritization method

Each enhancement has three ratings from 1 to 5:

- **Impact:** how much pain it removes for users and operators.
- **Confidence:** how sure the author is about the cause and the fix. A high value means that the evidence is [M] or [C].
- **Effort:** relative size. 5 is the largest.

The score is Impact × Confidence ÷ Effort. The ratings are the judgment of the author. The owner must score them again with knowledge of the team and the users.

| Enhancement | Impact | Confidence | Effort | Score |
|---|---|---|---|---|
| ENH-01 Honest contract and complete validation | 5 | 5 | 2 | 12.5 |
| ENH-10 Quality gates and evaluation | 4 | 5 | 2 | 10.0 |
| ENH-09 Repository scope and one source of truth | 3 | 5 | 2 | 7.5 |
| ENH-11 Supportability and observability | 3 | 5 | 2 | 7.5 |
| ENH-04 Stage 1: quick structure wins | 3 | 5 | 2 | 7.5 |
| ENH-02 Fit engine and layout grid | 5 | 4 | 3 | 6.7 |
| ENH-06 Reliable file delivery | 5 | 4 | 3 | 6.7 |
| ENH-08 Limits, state, and scale | 4 | 4 | 3 | 5.3 |
| ENH-07 Slide-level revision and provenance | 4 | 3 | 3 | 4.0 |
| ENH-03 Visual preview | 4 | 3 | 4 | 3.0 |
| ENH-04 Stages 2 and 3: template and user templates | 4 | 3 | 4 | 3.0 |
| ENH-12 Content model v2 | 4 | 2 | 5 | 1.6 |
| ENH-05 Equation pipeline | 3 | 2 | 4 | 1.5 |

> **Note:** A low score does not mean low value. ENH-05 and ENH-12 have low confidence because they need spikes and data. Do the spikes early. The scores then rise.

The roadmap follows dependencies and scores. ENH-10 comes early because it protects all other work.

### 12.2 Dependencies between enhancements

```mermaid
flowchart TD
    E10["ENH-10 Quality gates"] --> E01["ENH-01 Honest contract"]
    E10 --> E02["ENH-02 Fit engine"]
    E01 --> E02
    E01 --> E07["ENH-07 Slide operations"]
    E02 --> E04["ENH-04 Structured output"]
    E04 --> E07
    E09["ENH-09 Repository scope"] --> E05["ENH-05 Equations"]
    E09 --> E03["ENH-03 Preview"]
    E06["ENH-06 Delivery"] --> E08["ENH-08 Limits and state"]
    E08 --> E03
    E04 --> E12["ENH-12 Content model v2"]
    E01 --> E12
    E11["ENH-11 Supportability"] --> E08
```

### 12.3 Phases and exit criteria

**Phase 1: Trust the contract (release 0.4).**

Scope:

- ENH-01 (steps 1 to 9). Fix the 4:3 layout defect from ENH-02 step 1, because it breaks the parity rule.
- ENH-10 (Phase 1 items).
- ENH-11 (Phase 1 items).
- ENH-09 (Phase 1 items).
- ENH-06 (local part).
- ENH-08 (limits, cached hashes, index, deletion).
- ENH-05 (honest fallback, alt text, and the tool decision).

Exit criteria:

1. No known input makes `validate` and `render` disagree.
2. No content is lost without an issue in the response.
3. The Docker path in the response opens the file on the host.
4. A request of more than the slide limit is rejected before any render work.
5. Each failure has a request ID and a code.
6. The baseline values of Section 14 are measured and recorded.

**Phase 2: Fit and finish (releases 0.5 and 0.6).**

Scope: ENH-02, ENH-04 stage 1, ENH-06 (remote), ENH-07 (provenance and diff), ENH-12 (short term), the evaluation harness of ENH-10, and the spikes for ENH-03 and ENH-05.

Exit criteria:

1. The fit estimator meets the miss and false-alarm targets on the labeled sample.
2. The XML tests for bullets, number fields, alt text, and language pass.
3. A remote user can download a file through a short-lived link.
4. An evaluation report exists for at least two releases.
5. The spikes give written decisions.

**Phase 3: Round trip and scale (releases 0.7 to 1.0).**

Scope: ENH-03, ENH-07 (operations), ENH-04 stage 2, ENH-05, ENH-08 (when triggered), and ENH-12 (mid term).

Exit criteria:

1. A user can preview a deck before download.
2. A single-slide change uses a small request and leaves other slides unchanged.
3. The default output uses real layouts and a theme.
4. The schema is frozen as version 1 with a deprecation policy.

**After phase 3.** User templates, import of edited files, and the long-term content model.

### 12.4 Short-term and long-term solutions side by side

| Problem | Short-term solution | Long-term solution | Why this path |
|---|---|---|---|
| PRB-01 Fit | Budgets and a font-metric estimator | Constraint layout and image-based checks | Deterministic checks first. Images give truth later, but cost more. |
| PRB-02 Silent loss | Error or warning for each dropped item or field | One typed model that makes all contracts | The warning stops the damage now. The single source removes the cause. |
| PRB-03 Validation | Collect all errors, add codes and paths | Single source, conformance suite | One list of errors saves round trips. Single source stops drift. |
| PRB-04 Structure | Real bullets, fields, alt text, language | Template layouts and user templates | Quick wins first. The template needs a renderer version. |
| PRB-05 Equations | Honest fallback and alt text. Decide on the tools. | Native equations with an image fallback | A stub with a clear warning is better than silent raw text. |
| PRB-06 Delivery | Host path mapping. Short-lived links later. | Links and in-chat view through MCP Apps | Fix the documented path first. Then solve the remote case. |
| PRB-07 Revisions | Provenance and diff | Slide operations and limited import | Provenance costs little and prepares both later steps. |
| PRB-08 Limits | Hard limits, cached hashes, index | Storage interfaces, database, asynchronous jobs | Limits remove the risk now. Scale work follows real load. |
| PRB-09 Scope | Freeze legacy. Clean documents. Single version. | One core package or delete the legacy code | The final choice depends on the owner. |
| PRB-10 Quality | Parity and golden tests. Logs and codes. | Evaluation harness, visual tests, telemetry | Tests protect all other work. |

### 12.5 Evolution over the next 3 to 5 years

This outlook is a set of scenarios, not a forecast. Each period has a theme, the work that enables it, and tripwires. A tripwire is a signal that must change the plan.

| Period | Theme | What the product can do | Main enabling work |
|---|---|---|---|
| 2027 | Reliable decks | "Valid" means "renders as intended". The user sees fit warnings. The file is accessible. The user can always get the file. | ENH-01, 02, 04 (stage 1), 06, 09, 10, 11 |
| 2028 | Round trip and brand | The user previews slides. The model changes single slides. The system respects a college template. Many instances can run. | ENH-03, 04 (stages 2 and 3), 07, 08 |
| 2029 to 2030 | Platform | The IR is a documented standard. One IR gives PowerPoint, PDF, and HTML. Teams get quotas, audit, and retention. The chat shows an interactive slide view. | ENH-12, ENH-08 (asynchronous), ENH-03 (MCP Apps) |
| 2031 | Ecosystem | Other tools write or read the IR and pass a conformance suite. Templates are shared. A model checks its own slides from images. | Conformance suite, template exchange |

**External signals that support this direction.**

- The MCP specification of 2025-11-25 added tasks for long-running work. The specification marks tasks as experimental ([MCP tasks](https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks)). This fits the asynchronous design of ENH-08.
- MCP Apps lets a server show an interactive interface in the chat. A tool points to a `ui://` resource that the host shows in a sandbox ([MCP Apps announcement](https://blog.modelcontextprotocol.io/posts/2026-01-26-mcp-apps/), [Python SDK page](https://py.sdk.modelcontextprotocol.io/api/mcp/server/apps/)). This fits the preview and download features of ENH-03 and ENH-06.

*Content was rephrased for compliance with licensing restrictions.*

**Tripwires.**

| Signal | What it means | Response |
|---|---|---|
| Hosts make good PowerPoint files without a server [I] | The plain "make a file" value falls | Focus on what a host does not give: versions, templates, accessibility, audit, and a validation service for any IR |
| MCP tasks leave the experimental state | The asynchronous path becomes standard | Adopt it in ENH-08 and remove the custom job handle, if one exists |
| MCP Apps spreads across hosts | An in-chat editor becomes realistic | Build the slide viewer and the reorder control |
| More than about 50 concurrent users, or p95 render above 10 seconds | The single instance is the bottleneck | Start ENH-08 phases 2 and 3 |
| `python-pptx` stops or lags | The renderer depends on a weak base | Keep the renderer behind an interface. Study other writers. |
| Buyers ask for an accessibility standard | Accessibility becomes a sales need | Raise ENH-04 and produce the report |
| Model quality improves | Models may write better layouts | Keep fit and capacity checks. They stay useful as guard rails. |

---

## 13. Risks, secondary effects, and dependencies

### 13.1 Risk register

| ID | Risk or secondary effect | Likelihood | Impact | Response |
|---|---|---|---|---|
| R1 | Stricter validation lowers the first-pass success rate | Medium | Medium | Use warning first, then error. Measure the rate before and after (ENH-10). |
| R2 | Fit estimator false alarms make the model cut text that fits | Medium | Medium | Use warnings below 100 percent. Calibrate. Show estimates in the limits resource. |
| R3 | A renderer change breaks reproducibility of old versions | High | Medium | Record renderer profile and versions in the manifest. Keep `legacy_v1`. |
| R4 | The binary template is hard to review | High | Low | Add a structure test and a generator script. |
| R5 | A signed link leaks | Low | High | Short life, audit log, rate limit. Offer single use later. |
| R6 | The storage interface is more complex than the need | Medium | Medium | Build only two implementations. Use the triggers of Section 10.6. |
| R7 | Removal of unused tools breaks a user that the team does not know | Low | Medium | Put the change in the release notes. Keep the old image tag. |
| R8 | Removal of the AWS path removes value that the owner needs | Medium | High | Decide first (Q1). Tag and archive the last AWS commit. |
| R9 | MCP SDK changes break the server | Medium | Medium | Pin the version. Run a contract test in each release. Keep an adapter layer thin. |
| R10 | The preview tool adds security exposure through LibreOffice | Medium | High | Separate image, no network, non-root, read-only file system, resource limits. |
| R11 | Hosts differ in features such as images, links, and tasks | High | Medium | Publish `get_server_info`. Keep resource reads as a fallback. Keep a host matrix. |
| R12 | Font license or availability problems (`Aptos`, `Cambria Math`) | Medium | Medium | Use a font stack with safe fallbacks. Check licenses before you bundle fonts. |
| R13 | Scope growth in the content model | High | Medium | Add a feature only with evidence of need and with a schema version. |
| R14 | The team has less capacity than the plan needs | Unknown | High | Each phase ships on its own. Cut from the end of a phase, not the start. |
| R15 | Logs and telemetry store private content | Medium | High | Use a field allow list. Do not log IR text. Make telemetry opt-in. |
| R16 | Experimental MCP tasks change | Medium | Low | Put them behind a flag. Keep the direct path for small decks. |
| R17 | A new limit blocks a real large deck | Medium | Medium | Set limits from data. Make them configurable and visible. |
| R18 | Slide operations (ENH-07) create wrong merges | Medium | Medium | Support `dry_run`. Return a diff. Do not apply an import without consent. |

> **Caution:** R8 can cause the loss of work. Do not delete the AWS files before the owner confirms. Tag the commit first.

### 13.2 Secondary effects of the main choices

| Choice | Effect on other parts |
|---|---|
| Collect all errors (ENH-01) | The response is larger. Limit it to 25 issues. |
| Unknown fields become errors (ENH-01) | Some current prompts and hosts fail until they use `notes`. The deprecation path reduces the shock. |
| Layout in fractions (ENH-02) | All slide positions change slightly. Golden files change once. |
| Real bullets and fields (ENH-04) | The look in LibreOffice and Keynote can change. Test the matrix. |
| Template renderer (ENH-04) | Old and new versions look different. The manifest must say which one made each version. |
| Provenance tags (ENH-07) | The PPTX holds IDs and hashes. State this in the privacy notes. |
| Delete tools (ENH-08) | Immutability has an exception. Use soft delete and an audit entry. |
| Storage interface (ENH-08) | The test matrix doubles. Run the same tests against each implementation. |
| Slim image (ENH-09) | Equation and preview work needs a second image. |

### 13.3 Dependencies

**External dependencies**

| Dependency | Used for | Risk | Response |
|---|---|---|---|
| `python-pptx` | All rendering | Limited layout control. Slow release rate [I]. | Pin. Keep behind an interface. |
| MCP Python SDK (`mcp>=2,<3`) | Server and auth | New API [I] | Pin. Run a contract test per release. |
| PyJWT and an OIDC issuer | Remote auth | Provider outage | Cache the key set. Document the failure mode. |
| Pillow | Text measurement | Metrics differ from the target font | Calibrate against real renders. |
| LibreOffice | Preview | Security and fidelity | Separate image and limits. |
| TeX Live and `dvisvgm` | Equation fallback | Size and security | Separate image. `-no-shell-escape`. |
| Object storage | Signed links, many instances | Vendor tie | Use the storage interface. |
| Hosts | Delivery, preview, tasks | Feature gaps | Host matrix. Fallbacks. |
| Fonts | Look on the user machine | License and availability | Font stack. Check licenses. |

**Internal dependencies:** see Section 12.2.

---

## 14. Metrics and verification plan

### 14.1 First step: measure the baseline

Many baselines are not known today. The first task of Phase 1 is to measure them. Do not set final targets before this step. The targets in the table are proposals.

### 14.2 Metrics

| Metric | Definition | Baseline | Proposed target | Source of data |
|---|---|---|---|---|
| Parity violations | Inputs where `validate` passes and `render` fails | At least 2 known (P4, P19) | 0 | Generated test in CI |
| Silent loss types | Kinds of content that the renderer drops with no issue | At least 3 (P6, P11) | 0 | Golden tests |
| First-pass validation success | Share of decks that pass the first `validate` call | Unknown | At least 80 percent, then 95 percent | Evaluation harness, logs |
| Validate calls per deck | Mean count until a valid result | Unknown | 1.5 or less | Evaluation harness, logs |
| Overflow rate | Share of slides with text outside the box in a human review of a sample | Unknown | Less than 2 percent | Sample review, preview |
| Estimator quality | Miss rate and false-alarm rate against labeled slides | Not built | At most 10 percent each | Labeled sample |
| Accessibility pass rate | Share of required checks that pass in PowerPoint's checker | Expected to fail on every slide [I] | 100 percent of required checks | Manual check and `accessibility.json` |
| Revision cost | Output tokens for a one-slide change, as a share of a full IR | 100 percent | 15 percent or less | Evaluation harness |
| Latency | p50 and p95 of `validate` and `render` for 12 and 30 slides | 0.2 s and 0.4 s render, one run [M] | Set after measurement | Metrics |
| Metadata latency | `get_project` time at 100 versions | About 1 s, extrapolated [E] | 30 ms or less | Metrics |
| Delivery success | Share of sessions in which the user opens the file | Unknown | Set after measurement | User test, host test |
| Image size and known vulnerabilities | Size in MB and scan count | Not measured | Lower than baseline | Image scan |
| Time to diagnose | Minutes from ticket to cause | Not measurable today | Less than 10 minutes | Support log |
| Support tickets | Tickets per 100 decks | Unknown | Falling trend | Support log |

### 14.3 Verification steps by phase

| Phase | Verification |
|---|---|
| 1 | Run the permanent probe tests. Run the generated parity test. Run the container smoke test. Record the baselines. |
| 2 | Build and label the 200-slide sample. Calibrate the estimator. Run the first two evaluation reports. Run the XML structure tests. Test delivery on two hosts. |
| 3 | Run visual regression on the sample. Run the host and application matrix. Run the two-instance stress test. |

---

## 15. Open decisions and assumptions

### 15.1 Decisions the owner must make

| ID | Question | Why it matters | Affects |
|---|---|---|---|
| Q1 | Is the AWS application (S3) or the local web application (S2) still a product? | Decides between G3 and G4. Decides how many tests and documents stay. | ENH-09, ENH-05, PRB-09 |
| Q2 | Which hosts are first-class targets? | Delivery and preview depend on host features. | ENH-03, ENH-06 |
| Q3 | Who are the first 100 users: single educators on their own computer, or institutions on a shared service? | Decides the order of local and remote work. | ENH-06, ENH-08 |
| Q4 | Is a public container image or a PyPI package acceptable? | Decides if Docker is still the main install path. | ENH-09, README |
| Q5 | Which accessibility standard is the target? | Sets the checks and the report. | ENH-04 |
| Q6 | What are the rules for data retention, deletion, and region? | Sets storage and deletion features. | ENH-08, ENH-11 |
| Q7 | Will users bring college templates? How soon? | Raises the priority of ENH-04 stage 3. | ENH-04 |
| Q8 | What is the default font policy? | License and availability. | ENH-02, ENH-04 |
| Q9 | What share of decks has equations or diagrams? | Decides the investment in ENH-05. | ENH-05 |
| Q10 | What is the position on telemetry? | Privacy and learning. | ENH-11 |

### 15.2 Assumptions in this document

| ID | Assumption | If it is false |
|---|---|---|
| A1 | The main user is an educator who makes lecture decks. | Reorder the priorities. The slide types and the equation work may matter less. |
| A2 | The team is small. | Phases must be smaller. |
| A3 | Hosts support the MCP version of 2025-11-25 or later. | Tasks and Apps work must wait. |
| A4 | The probe results are valid for the container runtime. | Repeat the probes in the container. |
| A5 | Text-fit estimates with Arial metrics are a fair guide for `Aptos`. | The estimator needs a better proxy font. The spike in ENH-02 checks this. |
| A6 | The pivot from AWS to MCP is a real change of direction. | If AWS is still the main path, ENH-09 and ENH-07 change. |
| A7 | Users edit decks in PowerPoint after they receive them. | If not, ENH-07 import has a low value. |

---

## Appendix A. Evidence log

All probes ran on 2026-12-13 against the baseline commit. The scripts were temporary and are not in the repository. ENH-10 turns them into permanent tests.

| ID | What the probe did | Result |
|---|---|---|
| P1 | Compile the 12-slide example | 0.196 s. PPTX 64,587 bytes. ZIP 54,690 bytes. IR 6,668 bytes. |
| P2 | Compile the same IR twice. Compare hashes. | PPTX hash is equal (`0954f3cd…`). IR is equal. ZIP differs (`8d9c7ce5…` and `4c6c7eec…`). |
| P3 | Inspect the PPTX with `python-pptx` and XML search | Layout `Blank` on 12 of 12 slides. 0 title placeholders. 0 placeholders. Shape counts per slide: 4, 8, 6, 3, 7, 23, 5, 10, 12, 12, 5, 12. Bullets typed as `•`. Slide numbers typed as text. Core title and author empty. |
| P4 | Set theme to 4:3. Run `validate` and `render`. | `validate` returns valid. `render` raises "Compilation stopped by validation errors: Shape 3 extends beyond the slide canvas; ..." |
| P5 | Estimate text height with Pillow and Arial at 10 times scale. Label: estimate. | Six bullets of 245 characters: 7.80 inches in a 4.90-inch box. Text bottom 9.25 inches on a 7.50-inch slide. Five bullets of 110 characters: 4.61 inches. Example slide 3: 2.18 inches. A 72-character wide title: 2 lines. The manifest had no warning for the stress deck. |
| P6 | Render a summary with 6 items, a process with 7 steps, and an equation slide with 3 equations | 4 items, 5 steps, and 1 equation are drawn. `validate` returns no issue. |
| P7 | Run `latex_to_display` on 5 formulas | See the table in PRB-05. |
| P8 | Compute WCAG contrast ratios | White on accent: 2.80. Accent on primary: 4.68. Muted on background: 4.62. Light blue on primary: 7.67. Accent on background: 2.61. Secondary on pale green: 2.94. |
| P9 | Render 12 versions into one project and time reads | `get_project`: 26, 68, 122 ms at 2, 6, 12 versions. `list_versions`: 21, 52, 108 ms. Disk: 1,536,636 bytes. 10 files per version. |
| P10 | Measure the size of the render response | Response JSON 4,966 bytes. PPTX 64,590 bytes, about 86,120 bytes in base64. |
| P11 | Add `speaker_notes`, `image`, and `layout` to slides | `valid` is true. No issue. None of the fields appears in the canonical IR. |
| P12 | Make 3 deliberate errors in one deck | 1 error returned. `slide_id` is null. |
| P13 | Remove `presentation.slide_count` | The code accepts the deck. The schema marks the field as required. |
| P14 | Build the file URI for a container path | `file:///data/projects/proj_x/versions/v1/output/lecture.pptx`. The container was not run. The server code builds the URI from the path inside the container [C]. |
| P15 | Search visible slide text for a source name | The name `Nocedal` is not in any visible text. It is in the notes. 6 slides of the example have sources. |
| P16 | Search the slide XML for accessibility markers | 0 `descr` attributes. 0 `lang` attributes. 0 bullet elements. 0 placeholders. |
| P17 | Render decks of 30, 100, 500, 2,000 slides | 0.38, 0.90, 4.73, 27.0 seconds. PPTX 69 KiB, 170 KiB, 744 KiB, 2.9 MiB. Request size at 2,000 slides: 177.5 KiB. A minimal slide needs about 67 bytes, so about 75,983 fit in 5 MiB (derived). Python memory peak at 2,000 slides: 12.3 MB (measured in a separate run with tracing). |
| P18 | Send 13 malformed or unusual inputs to `validate` | Theme as a string: unhandled `AttributeError`. Slide count as the string "12": message "slide_count is 12, but 12 slides were supplied". Slide ID with a space: message "id is required". A `NaN` chart value: valid. Other cases returned handled errors. The probe printed errors only. The code adds warnings for long titles and for more than 6 bullets [C]. |
| P19 | Render a chart that has a `NaN` value | `render` raises `TypeError: NAN/INF not supported in write_number()` from the spreadsheet library. |

**Static findings [C].**

- No call to `subprocess`, `matplotlib`, `graphviz`, `cairosvg`, or `numpy` exists in `compiler/`.
- `boto3` is imported only in `worker.py`.
- No `logging`, `structlog`, `opentelemetry`, or metrics code exists in `compiler/`.
- The version string `0.3.1` appears in 7 files.
- CI jobs: Python tests, frontend type check and build, container build (no run).
- The test count is 26: 7 in `test_mcp_service.py`, 5 in `test_remote_auth.py`, 14 in `test_system.py`. Of these, 8 test the AWS-era code.

---

## Appendix B. Glossary

| Term | Meaning |
|---|---|
| Alt text | A text description of a picture, chart, or shape for a user who cannot see it |
| Artifact | A file that the server makes for a version |
| Canonical IR | The IR after the server fills defaults and removes unknown fields |
| Deck | A presentation: one IR and its rendered file |
| Host | The application that runs the model and connects to MCP servers |
| IR | Presentation IR. The JSON description of a deck |
| Layout | A named slide design in a PowerPoint template |
| MCP | Model Context Protocol. A protocol that connects a host to tools and data |
| Model | The large language model that the user runs in the host |
| OMML | Office Math Markup Language. The format of native equations in Office |
| Parity | The rule that `validate` and `render` give the same decision |
| Placeholder | A slot in a layout that holds a title, text, or an object |
| Provenance | Data that shows where a file or slide came from |
| Renderer | The code that turns an IR into a PowerPoint file |
| Resource | A data item that an MCP server offers to a host |
| Server | The LectureForge MCP server |
| Tenant | One user's separate storage area in remote mode |
| Tool | A function that an MCP server offers to a host |
| User | The person who asks the model for a deck |
| Validator | The code that checks an IR before a render |
| Version | One immutable render of a project |

---

## Appendix C. Documents that disagree with the code

| # | Document and statement | What the code does |
|---|---|---|
| 1 | `MCP.md`: the image "includes the native rendering utilities used for equations and export" | No code calls the tools (Section 5.6) |
| 2 | `README.md`, step 6: "Open the returned PowerPoint artifact" | In Docker mode the returned path is a container path (P14) |
| 3 | `REMOTE_DEPLOYMENT.md`: storage is keyed by `SHA-256(issuer + subject)` | The code hashes issuer, a NUL character, and subject. It keeps the first 32 hexadecimal characters. |
| 4 | `ARCHITECTURE.md`: "Bedrock authors Presentation IR" | The MCP path has no model. `MCP.md` says so. |
| 5 | Bundle README: "Rebuild from the repository root with `python lecture.py`" | `lecture.py` needs the installed package. The ZIP is not byte-reproducible (P2). |
| 6 | `AWS_DEPLOYMENT.md`: a personal local path in `Set-Location` | The path belongs to one computer and exposes a user name |
| 7 | Version `0.3.1` is typed in 7 files. AWS documents use `0.2.0`. The local server reports `LectureForge/0.2`. | No single source for the version |
| 8 | Schema: `slide_count` is required and the maximum is 100 | The code makes it optional and has no maximum (P13, P17) |
| 9 | Schema: `additionalProperties: false` on slides | The code ignores unknown fields (P11) |
| 10 | Prompts: "Correct every error" | The validator returns one error (P12) |
| 11 | `validate_content` has error rules for missing equations, charts, and steps | These rules cannot fire, because the constructors raise first |
| 12 | Local API `/api/compile` returns a 12-character project ID | The MCP service accepts only `proj_` plus 24 hexadecimal characters |
| 13 | Local API: "revisions" endpoint | It adds a note to the last slide. It does not change the deck. |
| 14 | `REMOTE_DEPLOYMENT.md`: the package is private by default. `README.md`: build the image from source. | No documented way to pull a pre-built image |
| 15 | Local planner answer text: "Replace with the verified result" | Placeholder text can reach a slide in the local API |

---

## Appendix D. Files reviewed

- Documents: `README.md`, `docs/ARCHITECTURE.md`, `docs/MCP.md`, `docs/REMOTE_DEPLOYMENT.md`, `docs/AWS_DEPLOYMENT.md`.
- MCP server: `compiler/app/mcp_server.py`, `mcp_service.py`, `remote_auth.py`.
- Renderer and model: `compiler/app/render.py`, `export.py`, `models/__init__.py`, `validation/__init__.py`.
- Older surfaces: `compiler/app/server.py`, `planner.py`, `worker.py`, `main.py`, `backend/*`, `frontend/app/page.tsx`, `infrastructure/template.yaml`.
- Contract and data: `schemas/presentation.schema.json`, `examples/gradient_descent.json`.
- Build and deploy: `Dockerfile`, `Dockerfile.mcp`, `compose.mcp.yaml`, `.github/workflows/*`, `pyproject.toml`, `requirements.txt`, `.env.example`, `.gitignore`, `scripts/verify.ps1`.
- Tests: `tests/test_mcp_service.py`, `test_remote_auth.py`, `test_system.py`.
- History: `git log` (3 commits).

---

## Appendix E. Writing standard used

**Standard.** The text follows the main rules of ASD-STE100, Simplified Technical English. The author applied the rules by hand.

**Rules applied:**

- Use short sentences. A descriptive sentence has 25 words or fewer. A step or instruction has 20 words or fewer.
- Use one idea in each sentence and short paragraphs.
- Use the active voice and the present tense where possible.
- Use one word for one meaning. Section 2 and Appendix B list the main terms.
- Do not use contractions.
- Use "must" for a requirement and "can" for a possibility.
- Use "Note" and "Caution" labels for important text.
- Write steps in the imperative form, in numbered lists.
- Use numerals for numbers. Write units in full.

**Limits of this check:**

- Technical names stay as they are: tool names, file names, library names, and product names. STE allows technical names.
- Subject terms such as "root cause", "latency", and "parity" stay. The glossary defines them.
- Tables, code blocks, and headings use fragments.
- The author did not check the text with a certified STE checker or against the full STE dictionary. A checker run is a recommended step before formal release.

---

## Appendix F. External sources

- [MCP specification, tasks (2025-11-25)](https://modelcontextprotocol.io/specification/2025-11-25/basic/utilities/tasks): tasks for long-running requests. The specification marks them as experimental.
- [MCP Apps announcement (2026-01-26)](https://blog.modelcontextprotocol.io/posts/2026-01-26-mcp-apps/): interactive user interfaces in MCP hosts.
- [MCP Python SDK, Apps page](https://py.sdk.modelcontextprotocol.io/api/mcp/server/apps/): how a tool refers to a `ui://` resource.

*Content was rephrased for compliance with licensing restrictions.*
