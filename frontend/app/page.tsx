"use client";

import { FormEvent, MouseEvent, useCallback, useEffect, useMemo, useState } from "react";

const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL || "http://127.0.0.1:8080").replace(/\/$/, "");
const DEVELOPMENT_USER = "local-development";
const ACTIVE_STATUSES = new Set(["QUEUED", "PLANNING", "VALIDATING", "VALIDATED", "RENDERING"]);

type Downloads = Record<string, string>;
type Project = {
  project_id: string;
  status: string;
  progress?: number;
  current_version?: string;
  error_message?: string;
  downloads?: Downloads;
};

type CreatedProject = Project & {
  template_upload: {url: string; key: string; expires_in: number};
};

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {"content-type": "application/json", ...(init?.headers || {})},
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || `Request failed (${response.status})`);
  return body as T;
}

function labelFor(key: string) {
  return key.replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase());
}

function readableError(value?: string): string {
  if (!value) return "Generation failed. Review the workflow logs.";
  let current: unknown = value;
  for (let depth = 0; depth < 4; depth += 1) {
    if (typeof current === "string") {
      try {
        current = JSON.parse(current);
        continue;
      } catch {
        return String(current);
      }
    }
    if (current && typeof current === "object") {
      const error = current as Record<string, unknown>;
      if (typeof error.errorMessage === "string") return error.errorMessage;
      if (typeof error.ErrorMessage === "string") return error.ErrorMessage;
      if (typeof error.Cause === "string") {
        current = error.Cause;
        continue;
      }
    }
    break;
  }
  return "Generation failed. Review the workflow logs.";
}

export default function Home() {
  const [topic, setTopic] = useState("Introduction to Gradient Descent");
  const [audience, setAudience] = useState("2nd-year engineering students");
  const [slideCount, setSlideCount] = useState(12);
  const [instructions, setInstructions] = useState("Build intuition, derive the update rule, include a worked example and an exercise.");
  const [template, setTemplate] = useState<File | null>(null);
  const [project, setProject] = useState<Project | null>(null);
  const [revision, setRevision] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("Ready to create your first lecture project.");

  const refresh = useCallback(async (projectId: string) => {
    try {
      const latest = await api<Project>(`/projects/${projectId}`);
      setProject(latest);
      if (latest.status === "COMPLETED") setNotice(`${latest.current_version || "Deck"} is ready to download.`);
      if (latest.status === "FAILED") setNotice(readableError(latest.error_message));
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Unable to refresh project status.");
    }
  }, []);

  useEffect(() => {
    if (!project || !ACTIVE_STATUSES.has(project.status)) return;
    const timer = window.setInterval(() => refresh(project.project_id), 4000);
    return () => window.clearInterval(timer);
  }, [project, refresh]);

  const progress = Math.max(0, Math.min(100, Number(project?.progress || 0)));
  const isActive = Boolean(project && ACTIVE_STATUSES.has(project.status));
  const downloadEntries = useMemo(() => Object.entries(project?.downloads || {}), [project?.downloads]);

  async function downloadArtifact(name: string, event: MouseEvent<HTMLAnchorElement>) {
    event.preventDefault();
    if (!project) return;
    setNotice(`Preparing a fresh ${labelFor(name).toLowerCase()} link…`);
    try {
      const latest = await api<Project>(`/projects/${project.project_id}`);
      setProject(latest);
      const url = latest.downloads?.[name];
      if (!url) throw new Error("The requested file is not available yet.");
      setNotice(`${latest.current_version || "Deck"} is ready to download.`);
      window.location.assign(url);
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Unable to prepare the download.");
    }
  }

  async function createProject(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setNotice("Creating the project record…");
    try {
      const created = await api<CreatedProject>("/projects", {
        method: "POST",
        body: JSON.stringify({
          user_id: DEVELOPMENT_USER,
          topic,
          audience,
          slide_count: slideCount,
          instructions,
        }),
      });
      if (template) {
        setNotice("Uploading the PowerPoint template directly to secure storage…");
        const upload = await fetch(created.template_upload.url, {
          method: "PUT",
          headers: {"content-type": "application/vnd.openxmlformats-officedocument.presentationml.presentation"},
          body: template,
        });
        if (!upload.ok) throw new Error(`Template upload failed (${upload.status})`);
      }
      setNotice("Starting the AWS generation workflow…");
      const queued = await api<Project>(`/projects/${created.project_id}/generate`, {
        method: "POST",
        body: JSON.stringify({user_id: DEVELOPMENT_USER}),
      });
      setProject({...created, ...queued, progress: 5});
      setNotice("Queued. Bedrock will plan the lecture before validation and rendering.");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Unable to create the project.");
    } finally {
      setBusy(false);
    }
  }

  async function reviseDeck() {
    if (!project || !revision.trim()) return;
    setBusy(true);
    setNotice("Creating a new immutable deck version…");
    try {
      const queued = await api<Project>(`/projects/${project.project_id}/revisions`, {
        method: "POST",
        body: JSON.stringify({user_id: DEVELOPMENT_USER, instructions: revision.trim()}),
      });
      setProject({...project, ...queued, progress: 5, downloads: undefined});
      setRevision("");
      setNotice("Revision queued. Unaffected slides will be preserved where possible.");
    } catch (error) {
      setNotice(error instanceof Error ? error.message : "Unable to start the revision.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main>
      <nav className="topbar">
        <a className="brand" href="#top" aria-label="LectureForge home">Lecture<span>Forge</span></a>
        <div className="pipeline"><i /> Bedrock plans <b>→</b> Python compiles</div>
      </nav>

      <section className="hero" id="top">
        <div className="heroCopy">
          <p className="eyebrow">Presentation-as-code for teaching</p>
          <h1>A strong lecture starts before PowerPoint opens.</h1>
          <p className="lede">Describe the learning outcome. LectureForge plans the narrative, validates a structured deck, and returns an editable presentation with its source.</p>
          <div className="flowline" aria-label="Generation stages">
            <span>Brief</span><b>→</b><span>Lecture IR</span><b>→</b><span>Validated deck</span><b>→</b><span>PPTX + source</span>
          </div>
        </div>

        <form className="brief" onSubmit={createProject}>
          <div className="formHeading"><span>01</span><div><h2>Shape the lecture</h2><p>The first version becomes an immutable baseline for later revisions.</p></div></div>
          <label>Topic<input value={topic} onChange={(e) => setTopic(e.target.value)} required maxLength={180} /></label>
          <div className="split">
            <label>Audience<input value={audience} onChange={(e) => setAudience(e.target.value)} required maxLength={140} /></label>
            <label>Slides<input type="number" min={6} max={30} value={slideCount} onChange={(e) => setSlideCount(Number(e.target.value))} /></label>
          </div>
          <label>Teaching requirements<textarea rows={4} value={instructions} onChange={(e) => setInstructions(e.target.value)} /></label>
          <label className="upload">Optional college template<input type="file" accept=".pptx,application/vnd.openxmlformats-officedocument.presentationml.presentation" onChange={(e) => setTemplate(e.target.files?.[0] || null)} /><span>{template ? template.name : "Choose a .pptx file"}</span></label>
          <button className="primary" disabled={busy || isActive}>{busy ? "Working…" : isActive ? "Generation in progress" : "Create presentation"}</button>
        </form>
      </section>

      <section className="projectPanel" aria-live="polite">
        <div className="statusIntro">
          <p className="eyebrow">Project status</p>
          <h2>{project ? project.status.toLowerCase().replaceAll("_", " ") : "No active project"}</h2>
          <p>{notice}</p>
          {project && <code>{project.project_id}{project.current_version ? ` · ${project.current_version}` : ""}</code>}
        </div>
        <div className="progressArea">
          <div className="progressMeta"><span>Workflow progress</span><strong>{progress}%</strong></div>
          <div className="track"><div style={{width: `${progress}%`}} /></div>
          <ol className="stages"><li>Content architecture</li><li>IR validation</li><li>Fargate compilation</li><li>Secure delivery</li></ol>
          {downloadEntries.length > 0 && <div className="downloads">{downloadEntries.map(([name, url]) => <a key={name} href={url} onClick={(event) => downloadArtifact(name, event)}>{labelFor(name)}</a>)}</div>}
        </div>
      </section>

      <section className="revisionPanel">
        <div><p className="eyebrow">Revision engine</p><h2>Change the deck without starting over.</h2><p>Every revision keeps the prior Presentation IR and output bundle available as a separate version.</p></div>
        <div className="revisionControl"><label>Revision instruction<textarea rows={4} placeholder="Example: add a numerical exercise after the learning-rate slide" value={revision} onChange={(e) => setRevision(e.target.value)} disabled={project?.status !== "COMPLETED"} /></label><button onClick={reviseDeck} disabled={busy || project?.status !== "COMPLETED" || !revision.trim()}>Create new version</button></div>
      </section>

      <footer><span>LectureForge</span><p>Frontend → API Gateway → Lambda → Step Functions → Bedrock + validation → Fargate → S3</p></footer>
    </main>
  );
}
