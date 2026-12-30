import type {
  AskResult, AuditEntry, DecisionGate, GateStatus, EvidenceDetail, EvidenceFilter, EvidenceItem, GateReport, RefineChange, RefineProposal, EvidenceLibrary, EvidenceRun, ChatRow, EvidenceScope, ResearchSettings, NotInSavedSources, CommentsResp, LockInfo, PresenceUser, Board, ConceptDetail, Decision, Gates, ConceptRow, Lenses, Members, Message, Mode, Project, ScanResult, Signal, SignalCategory, SignalDetail, SourceRow, DiscoveredPaper, DiscoverStandaloneResult, IngestSelectedResult, TaskDetail, TaskRow, Usage, WorkPackageComment, AttachmentRow, Person, ProjectRole, CanvasData, CanvasProposal, CanvasRecommendations, CanvasTrigger, MonitoringDashboard, MonitoringOverview, DecisionReport, DecisionVersion, FinalDocumentMessage, PipelineRunResult, PipelineStatus, TemplateWorkPackagesResult, KnowledgeSource,
} from "./types";
import type { IntakeResponse, ProjectDraft, ProjectInsights } from "./projectIntake";

if (!process.env.NEXT_PUBLIC_API_URL) {
  throw new Error("NEXT_PUBLIC_API_URL is not set. Add it to .env.local before running the app.");
}
// All browser→API traffic goes through the Next.js proxy (/api/backend/*  →  NEXT_PUBLIC_API_URL).
// This avoids CORS entirely: the proxy runs server-side, so the browser only ever talks to its own origin.
export const API_URL = "/api/backend";
/** The static Halden page can't read env vars, so it gets the proxy path in its URL (read by halden-bridge.js). */
export const HALDEN_SRC = `/halden.html?api=${encodeURIComponent(API_URL)}`;
const TOKEN_KEY = "kc_token";

// In-memory copy: when the browser cannot save (disk full, private mode, storage blocked) the user stays signed
// in for this visit instead of being bounced back to the sign-in form. The Halden frame reads it as parent.__kcToken.
let memoryToken: string | null = null;

export function getToken(): string | null {
  try { return window.localStorage.getItem(TOKEN_KEY) ?? memoryToken; } catch { return memoryToken; }
}
export function setToken(t: string | null): void {
  memoryToken = t;
  try { (window as unknown as { __kcToken?: string | null }).__kcToken = t; } catch { /* no window */ }
  try { t ? window.localStorage.setItem(TOKEN_KEY, t) : window.localStorage.removeItem(TOKEN_KEY); } catch { /* storage full or blocked */ }
}

/** Dev/launcher sign-in: a `#kc_token=...` URL fragment is stored, then removed from the address bar. */
export function consumeTokenFragment(): void {
  try {
    const m = /[#&]kc_token=([^&]+)/.exec(window.location.hash);
    if (!m) return;
    setToken(decodeURIComponent(m[1]));
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
  } catch { /* no window or storage blocked */ }
}

/**
 * Email/password sign-in (POST /auth/login on the gateway). This call
 * deliberately does NOT attach any stored Bearer token: a stale token must
 * never be sent with a login attempt, and on first sign-in there is no token
 * yet. The caller stores the returned token with setToken().
 */
export async function login(email: string, password: string): Promise<{ token: string }> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
  } catch {
    throw fail("POST", "/auth/login", 0, null);
  }
  const text = await res.text();
  let body: unknown = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = text; }
  if (!res.ok) throw fail("POST", "/auth/login", res.status, body);
  return body as { token: string };
}

/** The signed-in user's id, read from the token's `sub` for display only (the server never trusts this). */
export function currentUserId(): string | null {
  try {
    const part = getToken()?.split(".")[1];
    if (!part) return null;
    const json = atob(part.replace(/-/g, "+").replace(/_/g, "/"));
    const sub = JSON.parse(json).sub;
    return typeof sub === "string" ? sub : null;
  } catch { return null; }
}

export class ApiError extends Error {
  constructor(public status: number, public detail: unknown, message: string) { super(message); }
  /** FastAPI wraps structured errors as {detail: {...}}. */
  get code(): string | null {
    const d = this.detail as { error?: string } | string | null;
    return d && typeof d === "object" && typeof d.error === "string" ? d.error : null;
  }
}

/** The HTTP status of a failed api call, when the failure carries one (ApiError does). Duck-typed so
 * callers can branch on a 409 without depending on the error's class. */
export function httpStatusOf(e: unknown): number | null {
  if (e && typeof e === "object" && "status" in e && typeof (e as { status: unknown }).status === "number")
    return (e as { status: number }).status;
  return null;
}

/** FastAPI 422 bodies carry `detail` as an array of {loc, msg, type} errors. Turn the FIRST error
 * into one short plain-words sentence naming the field that failed, or null when no field can be
 * named (the caller then falls back to the generic message). Never shows raw JSON or the pydantic
 * type name. Defensive throughout: loc may or may not start with "body", msg may be any string,
 * and any unshaped entry falls through to null instead of throwing. */
function describeValidationErrors(errors: unknown): string | null {
  if (!Array.isArray(errors) || errors.length === 0) return null;
  const first = errors[0];
  if (!first || typeof first !== "object") return null;
  const err = first as { loc?: unknown; msg?: unknown; type?: unknown; input?: unknown };
  const rawLoc = Array.isArray(err.loc)
    ? err.loc.filter((p): p is string | number => typeof p === "string" || typeof p === "number")
    : [];
  // FastAPI prefixes every location with "body"; it is not a field name.
  const path = rawLoc[0] === "body" ? rawLoc.slice(1) : rawLoc;
  if (path.length === 0) return null;
  const msg = typeof err.msg === "string" ? err.msg : "";
  const type = typeof err.type === "string" ? err.type : "";
  const maxMatch = /at most (\d+)/.exec(msg);
  const max = maxMatch ? Number(maxMatch[1]) : null;
  const tooLong = type === "string_too_long" || /should have at most \d+ characters/.test(msg);
  const missing = type === "missing" || type === "string_too_short" || /field required/i.test(msg);
  const tooMany = type === "too_long" || /should have at most \d+ items/.test(msg);
  const pretty = (seg: string) => {
    const words = seg.replace(/_/g, " ").trim();
    return words ? words[0].toUpperCase() + words.slice(1) : seg;
  };
  // The rejected value, when pydantic echoes it back (e.g. a bad panel id). Shown only when it is
  // a short plain string, so nothing odd ever reaches the user.
  const input = typeof err.input === "string" && err.input.trim() && err.input.length <= 60 && !/[\r\n]/.test(err.input)
    ? err.input.trim() : null;

  const [head, ...rest] = path;
  if (head === "research_settings") {
    const field = rest[0];
    if (field === "panel") return input ? `Model panel '${input}' is not available` : "Model panel is not available";
    if (field === "repo_ids") return /unknown/i.test(msg) ? "Unknown source selected" : "Research settings are not valid";
    if (field === "evidence_scope") return "Evidence scope is not available";
    if (field === "reasoning") return "Reasoning option is not available";
    return "Research settings are not valid";
  }
  if (head === "name") {
    if (tooLong) return max ? `Project name is too long (max ${max} characters)` : "Project name is too long";
    if (missing) return "Project name is missing";
    return "Project name is not valid";
  }
  if (head === "charter" || head === "insights") {
    if (/too large/i.test(msg)) return "Project details are too large — shorten the draft";
    return "Project details are not valid";
  }
  if (head === "mode") return "Research mode is not available";
  if (head === "work_packages") {
    if (rest.length === 0) return tooMany ? (max ? `Too many work packages (max ${max})` : "Too many work packages") : "Work packages are not valid";
    const field = typeof rest[rest.length - 1] === "string" ? (rest[rest.length - 1] as string) : "";
    if (field === "brief") return tooLong ? "Work package brief is too long" : "Work package brief is not valid";
    if (field === "title") {
      if (tooLong) return max ? `Work package title is too long (max ${max} characters)` : "Work package title is too long";
      if (missing) return "Work package title is missing";
      return "Work package title is not valid";
    }
    if (field === "lead") return tooLong ? (max ? `Work package lead name is too long (max ${max} characters)` : "Work package lead name is too long") : "Work package lead is not valid";
    if (field === "due") return tooLong ? "Work package due date is too long" : "Work package due date is not valid";
    if (field) return `Work package ${field.replace(/_/g, " ")} is not valid`;
    return "Work package is not valid";
  }
  // Any other named field: humanise its last location segment instead of showing raw JSON.
  const last = [...path].reverse().find((p): p is string => typeof p === "string");
  if (!last) return null;
  const label = pretty(last);
  if (tooLong) return max ? `${label} is too long (max ${max} characters)` : `${label} is too long`;
  if (missing) return `${label} is missing`;
  if (type === "literal_error" || /input should be/i.test(msg)) return `${label} is not available`;
  return `${label} is not valid`;
}

export function describe(detail: unknown, status: number): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return describeValidationErrors(detail) ?? "The request was not valid.";
  if (detail && typeof detail === "object") {
    const d = detail as { detail?: unknown; note?: string; error?: string };
    if (d.error === "forbidden" && typeof (d as { required_role?: string }).required_role === "string")
      return `You need the ${(d as { required_role: string }).required_role.replace("_", " ")} role or higher for this.`;
    if (d.error === "budget_exceeded") return "This project's monthly model-call budget is used up. Ask an admin to raise it.";
    if (typeof d.note === "string") return d.note;
    if (Array.isArray(d.detail)) return describeValidationErrors(d.detail) ?? "The request was not valid.";
    if (d.detail != null) return describe(d.detail, status);
    if (typeof d.error === "string") return d.error;
  }
  return `Request failed (${status})`;
}

/** Every failed call is logged once, in one format, with the layer that failed (see public/halden-errors.js). */
function fail(method: string, path: string, status: number, body: unknown): ApiError {
  const detail = body && typeof body === "object" && "detail" in (body as object) ? (body as { detail: unknown }).detail : body;
  const err = new ApiError(status, detail, status === 0 ? "Cannot reach the server. Check that the gateway is running." : describe(body, status));
  const e = body && typeof body === "object" ? (body as { error?: unknown }).error : undefined;
  const info = e && typeof e === "object" ? (e as Record<string, unknown>) : {};
  const layer = status === 0 ? "network" : typeof e === "object" ? "ai" : typeof e === "string" ? "gateway" : status >= 500 ? "proxy" : "ai";
  console.error(`✖ ${method} ${path}: ${err.message}`, {
    status, code: info.code ?? err.code ?? `http_${status}`, layer, failedAt: info.where, requestId: info.request_id,
  });
  return err;
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken();
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, { ...init, headers });
  } catch {
    throw fail(init.method ?? "GET", path, 0, null);
  }
  const text = await res.text();
  let body: unknown = null;
  try { body = text ? JSON.parse(text) : null; } catch { body = text; }
  if (!res.ok) throw fail(init.method ?? "GET", path, res.status, body);
  return body as T;
}

const json = (b: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(b) });

/** POST that returns a file. Errors are parsed the same way as JSON calls. */
async function callBlob(path: string, body: unknown): Promise<{ blob: Blob; filename: string; fingerprint: string | null }> {
  const token = getToken();
  const headers = new Headers({ "Content-Type": "application/json" });
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let res: Response;
  try { res = await fetch(`${API_URL}${path}`, { method: "POST", headers, body: JSON.stringify(body) }); }
  catch { throw fail("POST", path, 0, null); }
  if (!res.ok) {
    const text = await res.text();
    let parsed: unknown = text;
    try { parsed = JSON.parse(text); } catch { /* not json */ }
    throw fail("POST", path, res.status, parsed);
  }
  const cd = res.headers.get("Content-Disposition") ?? "";
  const m = /filename="([^"]+)"/.exec(cd);
  return { blob: await res.blob(), filename: m?.[1] ?? "business_case.pdf", fingerprint: res.headers.get("X-Report-Fingerprint") };
}

/** A file that needs the signed-in user's token (images) as a local object URL. The caller revokes it. */
export async function authenticatedObjectUrl(path: string): Promise<string> {
  const token = getToken();
  const headers = new Headers();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let res: Response;
  try { res = await fetch(`${API_URL}${path}`, { headers }); }
  catch { throw fail("GET", path, 0, null); }
  if (!res.ok) throw fail("GET", path, res.status, await res.text());
  return URL.createObjectURL(await res.blob());
}

/** GET a file with the signed-in user's token and save it under the server's file name. */
async function download(path: string): Promise<void> {
  const token = getToken();
  const headers = new Headers();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let res: Response;
  try { res = await fetch(`${API_URL}${path}`, { headers }); }
  catch { throw fail("GET", path, 0, null); }
  if (!res.ok) {
    const text = await res.text();
    let parsed: unknown = text;
    try { parsed = JSON.parse(text); } catch { /* not json */ }
    throw fail("GET", path, res.status, parsed);
  }
  const m = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "");
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = m?.[1] ?? "document.docx";
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

export const api = {
  /** The whole project as a Word document. */
  downloadProjectDocument: (projectId: string) => download(`/projects/${projectId}/document.docx`),
  /** One work package's Workspace document as a Word file. */
  downloadWorkPackageDocument: (taskId: string) => download(`/tasks/${taskId}/document.docx`),
  exportBusinessCase: (threadId: string, body: unknown) => callBlob(`/threads/${threadId}/export/business-case`, body),
  projects: () => call<{ projects: Project[] }>("/projects").then((r) => r.projects),
  project: (id: string) => call<Project>(`/projects/${id}`),
  createProject: (name: string, mode: Mode) => call<Project>("/projects", json({ name, mode })),
  projectIntake: (body: {
    mode: "start" | "answer" | "finish" | "edit";
    text: string;
    draft: Partial<ProjectDraft>;
    asked: string[];
    history: { from: "ai" | "user"; text: string }[];
    round: number;
  }) => call<IntakeResponse>("/projects/intake", json(body)),
  projectInsights: (draft: ProjectDraft) => call<ProjectInsights>("/projects/insights", json({ draft })),
  /** Store the AI assessment on a project that already exists. */
  saveProjectInsights: (pid: string, insights: ProjectInsights) =>
    call<{ ok: boolean }>(`/projects/${pid}/insights`, { ...json({ insights }), method: "PUT" }),
  createProjectComplete: (body: {
    name: string;
    mode: Mode;
    meta: Record<string, string>;
    charter: ProjectDraft;
    work_packages: { title: string; brief: string; lead?: string; due?: string }[];
    insights?: ProjectInsights;
    intake_qa?: { question: string; answer: string }[];
    /** Evidence scope, repos, model panel and reasoning chosen in the wizard. */
    research_settings?: ResearchSettings;
  }) => call<Project & { work_packages: { id: string; title: string }[] }>("/projects/complete", json(body)),
  /** The people directory. Inactive people are included only when asked for. */
  people: (includeInactive = false) =>
    call<{ people: Person[] }>(`/people${includeInactive ? "?include_inactive=true" : ""}`).then((r) => r.people),
  createPerson: (body: { full_name: string; email?: string | null; department?: string | null; job_title?: string | null }) =>
    call<{ id: string; full_name: string }>("/people", json(body)),
  updatePerson: (id: string, body: Partial<{ full_name: string; email: string | null; department: string | null; job_title: string | null; active: boolean }>) =>
    call<{ id: string }>(`/people/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  /** Images attached to a project (PNG, JPEG, GIF or WebP, up to 10 MB). */
  uploadProjectAttachment: (projectId: string, file: File) => {
    const body = new FormData();
    body.append("file", file);
    return call<{ id: string; filename: string; content_type: string; size_bytes: number }>(
      `/projects/${projectId}/attachments`, { method: "POST", body });
  },
  listProjectAttachments: (projectId: string) =>
    call<{ attachments: AttachmentRow[] }>(`/projects/${projectId}/attachments`).then((r) => r.attachments),
  attachmentUrl: (attachmentId: string) => authenticatedObjectUrl(`/attachments/${attachmentId}/file`),
  deleteAttachment: (attachmentId: string) => call<null>(`/attachments/${attachmentId}`, { method: "DELETE" }),
  sources: (pid: string) => call<{ sources: SourceRow[] }>(`/projects/${pid}/sources`).then((r) => r.sources),
  upload: (pid: string, file: File) => {
    const f = new FormData();
    f.append("file", file);
    return call<{ source_id: string; chunks?: number }>(`/projects/${pid}/sources/upload`, { method: "POST", body: f });
  },
  discover: (pid: string, question: string, topN = 20, force = false) =>
    call<{ sources: { title?: string; status?: string }[]; dropped: unknown[]; errors: string[]; skipped?: boolean; existing_sources?: number; reason?: string }>(
      `/projects/${pid}/discover-and-ingest`, json({ question, top_n: topN, force })),
  /** Project-less discovery for the new-project wizard: searches scholarly sources before a project exists. */
  discoverStandalone: (question: string, opts?: { required_terms?: string[]; exclude_terms?: string[]; from_year?: number; top_n?: number }) =>
    call<DiscoverStandaloneResult>("/discover", json({
      question, required_terms: opts?.required_terms ?? [], exclude_terms: opts?.exclude_terms ?? [],
      from_year: opts?.from_year ?? null, top_n: opts?.top_n ?? 8,
    })),
  /** Ingest papers picked in the wizard into a project that now exists. Returns the ingested sources. */
  ingestSelected: (projectId: string, papers: DiscoveredPaper[]) =>
    call<IngestSelectedResult>(`/projects/${projectId}/sources/ingest-selected`, json({ papers })),
  tasks: (pid: string) => call<{ tasks: TaskRow[] }>(`/projects/${pid}/tasks`).then((r) => r.tasks),
  /** Add one work package to a project (its code, research task, Workspace document and evidence research). */
  createWorkPackage: (pid: string, body: { title: string; brief?: string; lead?: string; due?: string }) =>
    call<{ id: string; code: string; title: string }>(`/projects/${pid}/work-packages`, json(body)),
  /** Add the chosen feasibility work-package template's packages that are not on the project yet.
      "feasibility6" (the default) is the standard 6; "feasibility8" adds Standards & Qualification
      and UAE Supply Chain & Localization on top. Safe to repeat: ones already there are reported
      as existing, never duplicated. The template key is always sent, so the server picks the set. */
  addTemplateWorkPackages: (pid: string, template: "feasibility6" | "feasibility8" = "feasibility6") =>
    call<TemplateWorkPackagesResult>(`/projects/${pid}/work-packages/template`, json({ template })),
  /** Knowledge Library sources, optionally scoped to one project with ?project_id=. */
  knowledgeSources: (projectId?: string) =>
    call<{ sources: KnowledgeSource[] }>(
      `/knowledge/sources${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`,
    ).then((r) => r.sources),
  /** Start the full research pipeline: every work package runs in turn, then a synthesis step.
      Returns 202 with the run and its steps; poll pipelineStatus for progress. */
  pipelineRun: (pid: string) =>
    call<PipelineRunResult>(`/projects/${pid}/pipeline/run`, { method: "POST" }),
  /** The latest full-research run (null when none has run yet) and every work package's step. */
  pipelineStatus: (pid: string) =>
    call<PipelineStatus>(`/projects/${pid}/pipeline/status`),
  /** Ask the AI to suggest work packages for this project from its charter and sources. Writes nothing. */
  suggestWorkPackages: (pid: string) =>
    call<{ suggestions: { title: string; brief: string }[]; reply: string; model: string }>(
      `/projects/${pid}/suggest-work-packages`, { method: "POST" }),
  /** Change a work package's stage, progress, lead or due date. Send null to clear lead or due. */
  updateWorkPackage: (taskId: string, body: { stage?: string; progress?: number; lead?: string | null; due?: string | null }) =>
    call<{ code: string; lead_id: string | null; due_date: string | null; stage: string; progress: number }>(
      `/tasks/${taskId}/work-package`, { ...json(body), method: "PATCH" }),
  /** The decision gates of a project, as stored (their status included). */
  projectGates: (pid: string) => call<{ gates: DecisionGate[] }>(`/projects/${pid}/gates`).then((r) => r.gates),
  /** Set a decision gate's sign-off status. */
  setGateStatus: (pid: string, gateId: string, status: GateStatus) =>
    call<{ id: string; gate_name: string; status: GateStatus; decided_at: string | null }>(
      `/projects/${pid}/gates/${gateId}`, { ...json({ status }), method: "PATCH" }),
  createTask: (pid: string, title: string, brief?: string) =>
    call<{ id: string }>(`/projects/${pid}/tasks`, json({ title, brief: brief || null })),
  task: (id: string) => call<TaskDetail>(`/tasks/${id}`),
  /** Evidence Library for a project: totals, every work package run, and the evidence items (filtered). */
  projectEvidence: (pid: string, f: EvidenceFilter = {}) => {
    const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v) as [string, string][]).toString();
    return call<EvidenceLibrary>(`/projects/${pid}/evidence${qs ? `?${qs}` : ""}`);
  },
  taskEvidence: (tid: string) => call<{ run: EvidenceRun | null; items: EvidenceItem[] }>(`/tasks/${tid}/evidence`),
  monitoring: (pid: string) => call<MonitoringDashboard>(`/projects/${pid}/monitoring`),
  monitoringOverview: () => call<MonitoringOverview>(`/monitoring/overview`),
  monitoringCheck: (pid: string) =>
    call<{ checked: boolean; new_signals: number; relevant?: number; queries?: string[] }>(
      `/projects/${pid}/monitoring/check`, { method: "POST" }),
  monitoringSettings: (pid: string, body: { enabled?: boolean; interval_hours?: number }) =>
    call<{ settings: MonitoringDashboard["settings"] }>(`/projects/${pid}/monitoring/settings`,
      { method: "PUT", body: JSON.stringify(body) }),
  signalStatus: (pid: string, sid: string, status: "read" | "dismissed" | "unread") =>
    call<{ signal: unknown }>(`/projects/${pid}/monitoring/signals/${sid}`,
      { method: "PATCH", body: JSON.stringify({ status }) }),
  /** The decision report, with the final judge document when the pipeline synthesis wrote one
      (it may ride on the report itself or beside it, depending on the server version). */
  decision: (pid: string) =>
    call<{ report: DecisionReport | null; limitations_note: string; final_document?: DecisionReport["final_document"] }>(`/projects/${pid}/decision`),
  decisionGenerate: (pid: string) =>
    call<{ report: DecisionReport; limitations_note: string; final_document?: DecisionReport["final_document"] }>(`/projects/${pid}/decision/generate`, { method: "POST" }),
  decisionVersions: (pid: string) =>
    call<{ versions: DecisionVersion[] }>(`/projects/${pid}/decision/versions`),
  decisionVersion: (pid: string, rid: string) =>
    call<{ report: DecisionReport; limitations_note: string; final_document?: DecisionReport["final_document"] }>(`/projects/${pid}/decision/${rid}`),
  finalDocumentChat: (pid: string) =>
    call<{ messages: FinalDocumentMessage[] }>(`/projects/${pid}/final-document/chat`),
  finalDocumentAsk: (pid: string, question: string, reportId?: string) =>
    call<{ messages: FinalDocumentMessage[]; suggestions: string[] }>(
      `/projects/${pid}/final-document/chat`,
      { method: "POST", body: JSON.stringify({ question, report_id: reportId ?? null }) }),
  saveFinalDocumentEdit: (pid: string, rid: string, body: string, baseVersion: number) =>
    call<{ report: DecisionReport; created_new_version: boolean }>(
      `/projects/${pid}/decision/${rid}/document`,
      { method: "PUT", body: JSON.stringify({ body, base_version: baseVersion }) }),
  decisionApprove: (pid: string, rid: string) =>
    call<{ report: DecisionReport; limitations_note: string; final_document?: DecisionReport["final_document"] }>(`/projects/${pid}/decision/${rid}/approve`, { method: "POST" }),
  /** Update part of a project's research settings (only the fields sent change). Used for the
      source category/provider selection; the returned settings are what the server stored. */
  updateResearchSettings: (pid: string, body: Partial<ResearchSettings>) =>
    call<{ id: string; research_settings: ResearchSettings }>(
      `/projects/${pid}/research-settings`, { method: "PUT", body: JSON.stringify(body) }),
  /** Follow-up questions to offer after an answer. Best-effort: any failure or unexpected shape
      returns an empty list, so the chat simply shows no chips and never an error. */
  suggestions: async (pid: string, body: { thread_id?: string; question: string; answer?: string }): Promise<string[]> => {
    try {
      const raw = await call<unknown>(`/projects/${pid}/suggestions`,
        json({ question: body.question.slice(0, 4000), answer: (body.answer ?? "").slice(0, 19000) }));
      const list = Array.isArray(raw) ? raw
        : raw && typeof raw === "object"
          ? ((raw as { suggestions?: unknown; questions?: unknown }).suggestions
            ?? (raw as { questions?: unknown }).questions)
          : null;
      if (!Array.isArray(list)) return [];
      return list
        .map((s) => (typeof s === "string" ? s : s && typeof s === "object"
          ? String((s as { question?: unknown; text?: unknown }).question ?? (s as { text?: unknown }).text ?? "")
          : ""))
        .map((s) => s.trim())
        .filter(Boolean)
        .slice(0, 2);
    } catch {
      return [];
    }
  },
  /** The references block as rich text, for the Workspace's "Insert references" action. */
  taskReferences: (tid: string) => call<{ heading: string; doc: unknown }>(`/tasks/${tid}/evidence/references`),
  /** The gate report for a work package: research, evidence, sources, measurements and audit trail. */
  taskReport: (tid: string) => call<GateReport>(`/tasks/${tid}/evidence/report`),
  /** Refinement bar: suggests field changes for a request. Writes nothing. */
  refinePropose: (pid: string, instruction: string) =>
    call<RefineProposal>(`/projects/${pid}/refine/propose`, json({ instruction })),
  /** Refinement bar: writes the changes the user confirmed. */
  refineApply: (pid: string, changes: RefineChange[]) =>
    call<{ applied: number }>(`/projects/${pid}/refine/apply`, json({ changes })),
  /** Run (or run again) the research for one work package. */
  runTaskEvidence: (tid: string) => call<{ task_id: string; status: string }>(`/tasks/${tid}/evidence/run`, { method: "POST" }),
  /** Cancel a live research run for one work package: the run is stored as failed with the server's
   * cancellation note ("The research was cancelled."). 409 when there is no live run or it already finished. */
  cancelTaskEvidence: (tid: string) => call<{ task_id: string; status: string }>(`/tasks/${tid}/evidence/cancel`, { method: "POST" }),
  evidenceDetail: (tid: string, itemId: string) => call<EvidenceDetail>(`/tasks/${tid}/evidence/${itemId}`),
  /** The work package's Workspace document (plain text). `version` is what the next save must send back. */
  workPackageDocument: (taskId: string) =>
    call<{ task_id: string; title: string; body: string; format: "plain" | "tiptap" | "sfdt"; version: number; updated_at: string | null; ai_drafted: boolean }>(`/tasks/${taskId}/document`),
  /** body is the editor's document: JSON in format "sfdt" (Syncfusion) or "tiptap". Stale versions are refused with HTTP 409. */
  saveWorkPackageDocument: (taskId: string, body: string, base_version: number, format: "tiptap" | "sfdt" = "tiptap") =>
    call<{ task_id: string; version: number }>(`/tasks/${taskId}/document`,
      { method: "PUT", body: JSON.stringify({ body, base_version, format }) }),
  workPackageComments: (taskId: string) =>
    call<{ comments: WorkPackageComment[] }>(`/tasks/${taskId}/comments`).then((r) => r.comments),
  /** A comment on selected text (anchorText), or a reply to a thread (parentId). */
  addWorkPackageComment: (taskId: string, body: string, anchorText?: string, parentId?: string) =>
    call<{ id: string }>(`/tasks/${taskId}/comments`, json({ body, anchor_text: anchorText ?? null, parent_id: parentId ?? null })),
  deleteWorkPackageComment: (taskId: string, commentId: string) =>
    call<null>(`/tasks/${taskId}/comments/${commentId}`, { method: "DELETE" }),
  /** Delete a work package (its research task) and everything that belongs to it. */
  deleteTask: (taskId: string) =>
    call<null>(`/tasks/${taskId}`, { method: "DELETE" }),
  resolveWorkPackageComment: (taskId: string, commentId: string, resolved: boolean) =>
    call<{ id: string; resolved: boolean }>(`/tasks/${taskId}/comments/${commentId}`, { method: "PUT", body: JSON.stringify({ resolved }) }),
  setTaskSources: (id: string, source_ids: string[]) =>
    call<{ source_ids: string[] }>(`/tasks/${id}/sources`, { method: "PUT", body: JSON.stringify({ source_ids }) }),
  approve: (id: string) => call<{ status: string; source_lock_hash: string }>(`/tasks/${id}/approve`, { method: "POST" }),
  createThread: (taskId: string, title?: string) =>
    call<{ id: string }>(`/tasks/${taskId}/threads`, json({ title: title || null })),
  thread: (threadId: string) =>
    call<{ id: string; task_id: string; project_id: string }>(`/threads/${threadId}`),
  messages: (threadId: string) =>
    call<{ messages: Message[] }>(`/threads/${threadId}/messages`).then((r) => r.messages),
  scanSignals: (pid: string, categories: SignalCategory[]) =>
    call<ScanResult>(`/projects/${pid}/signals/scan`, json({ categories })),
  signals: (pid: string, q: { category?: string; status?: string; confidence_?: string } = {}) => {
    const qs = new URLSearchParams(Object.entries(q).filter(([, v]) => v) as [string, string][]).toString();
    return call<{ signals: Signal[] }>(`/projects/${pid}/signals${qs ? `?${qs}` : ""}`).then((r) => r.signals);
  },
  signal: (id: string) => call<SignalDetail>(`/signals/${id}`),
  signalAction: (id: string, action: "dismiss" | "promote" | "restore" | "merge", body?: unknown) =>
    call<{ status: string }>(`/signals/${id}/${action}`, { method: "POST", ...(body ? { body: JSON.stringify(body) } : {}) }),
  /** Canvas view for one work package: the AI-asked/answered questions and the project's signals. */
  canvas: (taskId: string) => call<CanvasData>(`/tasks/${taskId}/canvas`),
  /** Propose document updates from one question or signal. Writes nothing. */
  canvasRecommendations: (taskId: string, trigger: CanvasTrigger, instruction?: string) =>
    call<CanvasRecommendations>(`/tasks/${taskId}/canvas/recommendations`,
      json({ trigger, instruction: instruction ?? null })),
  /** Apply one approved proposal to the work package document, at the given base version. */
  canvasApply: (taskId: string, proposal: CanvasProposal, base_version: number) =>
    call<{ task_id: string; version: number }>(`/tasks/${taskId}/canvas/apply`, json({ proposal, base_version })),
  concepts: (pid: string) => call<{ concepts: ConceptRow[] }>(`/projects/${pid}/concepts`).then((r) => r.concepts),
  createConcept: (pid: string, title: string, signal_ids: string[]) =>
    call<{ id: string }>(`/projects/${pid}/concepts`, json({ title, signal_ids })),
  concept: (id: string) => call<ConceptDetail>(`/concepts/${id}`),
  saveSection: (id: string, key: string, body: string, base_version: number) =>
    call<{ version: number }>(`/concepts/${id}/sections/${key}`, { method: "PUT", body: JSON.stringify({ body, base_version }) }),
  score: (id: string, criterion: string, score: number) =>
    call<unknown>(`/concepts/${id}/scores`, { method: "PUT", body: JSON.stringify({ criterion, score }) }),
  conceptStatus: (id: string, status: string) =>
    call<unknown>(`/concepts/${id}/status`, { method: "PUT", body: JSON.stringify({ status }) }),
  generateLenses: (id: string, departments?: string[]) =>
    call<Record<string, { status: string; statements: number }>>(`/concepts/${id}/lenses/generate`, json(departments ? { departments } : {})),
  lenses: (id: string) => call<Lenses>(`/concepts/${id}/lenses`),
  board: (pid: string) => call<Board>(`/projects/${pid}/pipeline`),
  gates: (id: string) => call<Gates>(`/concepts/${id}/gates`),
  decisions: (id: string) => call<{ decisions: Decision[] }>(`/concepts/${id}/decisions`).then((r) => r.decisions),
  decide: (id: string, action: string, reason: string, override = false) =>
    call<{ from: string; to: string }>(`/concepts/${id}/decisions`, json({ action, reason, override })),
  members: (pid: string) => call<Members>(`/projects/${pid}/members`),
  /** Add a member with a custom role (roleId) or with a level alone (role). */
  addMember: (pid: string, user_id: string, roleOrId: { role?: string; role_id?: string }) =>
    call<unknown>(`/projects/${pid}/members`, json({ user_id, ...roleOrId })),
  /** One-click role change: pass the custom role (role_id) or a level (role). */
  setRole: (pid: string, uid: string, roleOrId: { role?: string; role_id?: string }) =>
    call<unknown>(`/projects/${pid}/members/${uid}`, { method: "PUT", body: JSON.stringify(roleOrId) }),
  roles: (pid: string) => call<{ roles: ProjectRole[]; your_role: string; role_restrictions: boolean }>(`/projects/${pid}/roles`),
  createRole: (pid: string, body: { name: string; level: string }) => call<{ id: string }>(`/projects/${pid}/roles`, json(body)),
  updateRole: (pid: string, roleId: string, body: { name?: string; level?: string }) =>
    call<unknown>(`/projects/${pid}/roles/${roleId}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteRole: (pid: string, roleId: string) => call<null>(`/projects/${pid}/roles/${roleId}`, { method: "DELETE" }),
  removeMember: (pid: string, uid: string) => call<unknown>(`/projects/${pid}/members/${uid}`, { method: "DELETE" }),
  audit: (pid: string, q: { action?: string; before?: number } = {}) => {
    const qs = new URLSearchParams(Object.entries(q).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => [k, String(v)])).toString();
    return call<{ entries: AuditEntry[]; next_before: number | null }>(`/projects/${pid}/audit${qs ? `?${qs}` : ""}`);
  },
  usage: (pid: string) => call<Usage>(`/projects/${pid}/usage`),
  setBudget: (pid: string, monthly_call_budget: number | null) =>
    call<unknown>(`/projects/${pid}/budget`, { method: "PUT", body: JSON.stringify({ monthly_call_budget }) }),
  presence: (id: string) => call<{ users: PresenceUser[] }>(`/concepts/${id}/presence`).then((r) => r.users),
  heartbeat: (id: string, section: string | null) => call<unknown>(`/concepts/${id}/presence`, json({ section })),
  locks: (id: string) => call<{ locks: LockInfo[] }>(`/concepts/${id}/locks`).then((r) => r.locks),
  lock: (id: string, key: string) => call<unknown>(`/concepts/${id}/sections/${key}/lock`, { method: "POST" }),
  unlock: (id: string, key: string) => call<unknown>(`/concepts/${id}/sections/${key}/lock`, { method: "DELETE" }),
  comments: (id: string) => call<CommentsResp>(`/concepts/${id}/comments`),
  addComment: (id: string, body: string, stance: string, section: string | null, parent_id?: string) =>
    call<unknown>(`/concepts/${id}/comments`, json({ body, stance, section, parent_id: parent_id ?? null })),
  resolveComment: (cid: string, resolved: boolean) => call<unknown>(`/comments/${cid}/resolve`, json({ resolved })),
  ask: (threadId: string, question: string) => call<AskResult>(`/threads/${threadId}/ask`, json({ question })),
  /** Open-discovery ask: the server picks the sources from the scope and the chat's history. */
  askOpen: (threadId: string, question: string, scope: EvidenceScope, evidence: "auto" | "online" = "auto") =>
    call<AskResult | NotInSavedSources>(`/threads/${threadId}/ask`,
      json({ question, scope, online: scope !== "uploads", evidence })),
  progress: (threadId: string) => call<{ steps: string[] }>(`/threads/${threadId}/progress`).then((r) => r.steps),
  /** Live steps of a running evidence run (same steps as progress, keyed by work package task), plus the paper
   * counts the run genuinely knows right now: papers_done only while papers are being stored, papers_total
   * once retrieval has picked papers or the models are reading them. Either may be null — no count, no percent. */
  taskProgress: (taskId: string) =>
    call<{ steps: string[]; papers_done: number | null; papers_total: number | null }>(
      `/tasks/${taskId}/evidence/progress`),
  chats: (pid: string) => call<{ chats: ChatRow[] }>(`/projects/${pid}/chats`).then((r) => r.chats),
  createChat: (pid: string, title: string) => call<{ id: string; title: string }>(`/projects/${pid}/chats`, json({ title })),
};
