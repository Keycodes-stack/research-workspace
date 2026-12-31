export type Mode = "open_discovery" | "closed_repository";
export type TaskStatus = "draft" | "approved" | "running" | "complete";
export type AnswerKind = "consensus" | "disagreement" | "insufficient_evidence" | "papers";

export interface Project {
  id: string; name: string; mode: Mode; created_at?: string; role?: string;
  /** URL name (spec /projects/[slug]); null for projects created before slugs existed. */
  slug?: string | null;
  /** Draft, Active, In Progress, Pending Approval, Completed or Parked. */
  status?: string;
  /** Reference code shown in the directory, e.g. P-010. */
  code?: string | null;
  governance_stage?: string;
  project_lead?: string | null;
  /** Number of work packages and the average of their progress (null when there are none). */
  work_packages?: number;
  progress?: number | null;
  /** String summaries plus the structured project charter saved on creation. */
  meta?: Record<string, unknown>;
  /** Research settings chosen in the new-project wizard (backend `research_settings` JSONB). */
  research_settings?: ResearchSettings | null;
}
export interface SourceRow {
  id: string; title: string | null; doi: string | null; filename: string | null;
  origin: string; fulltext: string; year: number | null; page_count: number | null; chunks: number;
  category?: string; provider?: string | null; venue?: string | null; source_url?: string | null;
}
export type SourceCategory = "academic" | "standards" | "industry" | "manufacturer" | "commercial";
/** Per-category source-count targets (min–max) the monitoring overview reports against.
    The server may send them; until it does the UI falls back to its own constants. */
export type SourceTargets = Partial<Record<SourceCategory,
  { min: number; max: number } | [number, number]>>;
/** One Knowledge Library source row; project fields are present when the server scopes it. */
export type KnowledgeSource = SourceRow & {
  project_id?: string | null; project_name?: string | null; created_at?: string | null;
};
export type SignalAssessment = {
  summary: string; impact: string | null;
  severity: "high" | "medium" | "low";
  relevance: "direct" | "indirect" | "weak";
  confidence: "high" | "medium" | "low";
  model?: string;
};
export type EvidenceSignal = {
  id: string; project_id: string; kind: string; title: string; detail: string | null;
  source_doi: string | null; source_url: string | null; category: string | null;
  affected_item_ids: string[]; status: "unread" | "read" | "dismissed"; created_at: string;
  assessment?: SignalAssessment | null; angle?: string | null;
  provider?: string | null; strength?: number | null;
};
export type ProjectRadar = {
  categories: Record<string, { n: number; unread: number }>;
  angles: Record<string, number>;
  by_day: { day: string; count: number }[];
  sources: Record<string, number>;
};
export type DecisionGateInfo = { gate_name: string; target_date: string | null; status: string };
export type MonitoringDashboard = {
  settings: { enabled: boolean; interval_hours: number; last_checked_at: string | null;
              next_check_at: string | null; last_result: string | null };
  signals: EvidenceSignal[];
  counts: { unread: number; total: number; last_7_days: number };
  signals_by_day: { day: string; count: number }[];
  source_categories: Record<string, number>;
  /** Whole-table signal counts for the radar (the signals list itself is capped). */
  signal_categories?: Record<string, number>;
  signal_angles?: Record<string, number>;
  /** Per-category source targets, when the server sends them (UI constants otherwise). */
  source_targets?: SourceTargets | null;
  gates?: DecisionGateInfo[];
  affected_findings?: Record<string, {
    id: string; claim_text: string; technology: string | null;
    operating_conditions: string | null; confidence: string | null; status: string;
  }>;
};
export type GlobalSignal = EvidenceSignal & {
  project_name: string; project_slug: string | null;
};
export type MonitoringOverview = {
  projects: {
    id: string; name: string; slug: string | null; unread: number; total: number;
    enabled: boolean | null; interval_hours: number | null;
    last_checked_at: string | null; next_check_at: string | null;
  }[];
  signals: GlobalSignal[];
  counts: { unread: number; total: number; projects: number };
  radar?: Record<string, ProjectRadar>;
  gates?: Record<string, DecisionGateInfo>;
  /** Per-category source targets, when the server sends them (UI constants otherwise). */
  source_targets?: SourceTargets | null;
};
/** The final judge document: the closing feasibility write-up the pipeline leaves behind.
    Every field is optional — the view renders what arrived and falls back to the report
    summary for the rest, never inventing a section. */
export interface FinalDocument {
  title?: string | null;
  feasibility?: string | null;
  comparison?: string | null;
  risks?: string | { risk: string; detail?: string; severity?: string }[] | null;
  recommendation?: string | null;
  evidence_links?: (string | { label?: string; title?: string; url?: string })[] | null;
  limitations?: string | null;
  sections?: { title?: string; heading?: string; body?: string; text?: string }[] | null;
  /** Deliverable-labelled sections, when the server sends them under these names.
      The view falls back to feasibility/comparison/risks above for older documents. */
  research_report?: string | null;
  material_comparison?: string | null;
  manufacturing?: string | null;
  financial?: string | null;
  risk_register?: string | { risk: string; detail?: string; severity?: string }[] | null;
  decision?: string | null;
  monitoring?: string | null;
  evidence_index?: string | null;
  /** Panel-of-models comparison rows, when the server sends them. */
  model_comparison?: ModelComparisonRow[] | null;
}
/** One panel-of-models comparison row: a topic, what each model said, evidence status. */
export type ModelComparisonRow = {
  topic: string;
  model_a: string;
  model_b: string;
  evidence_status: string;
};
/** One final document version in the versions list. */
export type DecisionVersion = {
  id: string; recommendation: "go" | "conditional_go" | "no_go";
  status: "draft" | "approved"; approved_at: string | null; created_at: string;
  has_document: boolean; findings: number;
};
/** One message in the final document chat thread. */
export type FinalDocumentMessage = {
  id: string; report_id: string | null; role: "user" | "assistant"; content: string;
  citations: { seq: number; label: string; claim: string; source_title: string | null;
    doi: string | null; source_url: string | null }[];
  model: string | null; created_at: string;
};
export type DecisionReport = {
  id: string; recommendation: "go" | "conditional_go" | "no_go"; summary: string;
  risks: { risk: string; detail: string; severity: string }[];
  evidence_ids: string[]; status: "draft" | "approved";
  approved_at: string | null; created_at: string;
  /** Present once the pipeline's synthesis step has written the final document. */
  final_document?: FinalDocument | string | null;
  /** Word-editor (SFDT) edited copy, once someone edits this version. */
  edited_sfdt?: string | null;
  edited_version?: number;
  edited_from?: string | null;
};
/** One paper returned by project-less discovery (POST /discover) for the new-project wizard. */
export interface DiscoveredPaper {
  title: string; doi: string | null; authors: string[]; venue: string | null;
  year: number | null; cited_by_count: number; abstract: string | null;
  source_url: string | null; pdf_url: string | null; origin: string;
}
export interface DiscoverStandaloneResult {
  papers: DiscoveredPaper[];
  dropped: { title: string; doi: string | null; reason: string }[];
  stats: Record<string, unknown>;
  errors: string[];
}
/** What POST /projects/{id}/sources/ingest-selected returns: ingested/known sources, and papers it could not ingest. */
export interface IngestSelectedResult {
  sources: { source_id: string; title: string; doi: string | null; status: string }[];
  skipped: { title: string; doi: string | null; reason: string }[];
}
/** A research task. The work package fields come from its work_packages row (null for a task without one). */
export interface TaskRow {
  id: string; title: string; brief: string | null; status: TaskStatus; created_at: string;
  code?: string | null; lead_id?: string | null; due_date?: string | null; stage?: string | null; progress?: number | null;
  /** Titles of the work packages this one depends on. */
  depends_on?: string[];
}
export type GateStatus = "Pending" | "Approved" | "Changes Requested";
/** A decision gate as stored for the project. */
export interface DecisionGate {
  id: string; gate_name: string; target_date: string | null; decision_owner: string | null; approver: string | null;
  acceptance_criteria: string | null; gate_scope: string | null; status: GateStatus; decided_at: string | null;
}
/** A person in the organization's directory (sponsors, project leads and core team are chosen from it). */
export interface Person { id: string; full_name: string; email: string | null; department: string | null; job_title: string | null; active: boolean }
export interface AttachmentRow { id: string; filename: string; content_type: string; size_bytes: number; created_at: string }
export interface WorkPackageComment {
  id: string; author: string; body: string; resolved: boolean; created_at: string;
  /** The text the comment is about (null for replies). */
  anchor_text: string | null;
  /** The first comment of the thread, for replies. */
  parent_id: string | null;
  resolved_by: string | null; resolved_at: string | null;
}
export interface ThreadRow { id: string; title: string | null; created_at: string }
export interface TaskDetail {
  id: string; project_id: string; title: string; status: TaskStatus; mode: Mode;
  source_lock_hash: string | null; source_ids: string[]; threads: ThreadRow[];
}

export interface ChunkMeta {
  label: string; source_id: string; filename: string | null; doi: string | null;
  page_start: number | null; page_end: number | null; sha256: string; text: string;
  /** user_upload | openalex | europe_pmc | unpaywall ...; a link to the paper (DOI or source URL) when known */
  origin?: string; url?: string | null; in_library?: boolean;
}
export interface FinalClaim {
  text: string; chunk_ids: string[]; quote: string; conditions: string | null;
  confirmed: boolean; match_kind: string | null; match_score: number; seals: Record<string, string>;
}
export interface Position {
  text: string; conditions: string | null; chunk_ids: string[]; quote: string;
  verified: boolean; match_kind: string | null; seals: Record<string, string>;
}
export interface Conflict {
  topic: string; position_a: Position | null; position_b: Position | null;
  explanation: string; detected_by: "judge" | "numeric" | "status";
}
export interface ModelClaim { text: string; conditions: string | null; chunk_ids: string[]; quote: string }
export interface Disagreement {
  reason: string; conflicts: Conflict[]; model_a_claims: ModelClaim[]; model_b_claims: ModelClaim[];
}
export interface Gate {
  threshold: number; top_similarity: number | null; passed: boolean; corrupt_chunks_dropped: number;
  /** open discovery: where the answer came from, how many sources were searched and read */
  evidence_from?: "online_search" | "saved_sources"; saved_sources?: number; papers_read?: number;
  online?: { found?: number; stored?: number; full_text?: number; abstract_only?: number } | null;
}
export interface AskResult {
  message_id: string; kind: AnswerKind; reason: string; content: string;
  claims: FinalClaim[]; disagreement: Disagreement | null; top_similarity: number | null;
  verification: { status: string; verified: number; purged: number };
  gate: Gate; chunks: Record<string, ChunkMeta>;
  related?: string[];   // closest passages when nothing could be verified (shown as unverified evidence)
  timings?: { total_s?: number };
  /** Each model's own claims and verdict. Absent on answers saved before the side-by-side view. */
  models?: Partial<Record<"model_a" | "model_b", ModelBreakdown>> | null;
  /** The closing statement from the cross-check. Absent on older answers. */
  statement?: string | null;
  /** Follow-up questions the server suggests after this answer, when it sends them inline.
      Absent otherwise — the chat then asks POST /projects/{id}/suggestions, and shows no
      chips at all if that fails too. */
  suggestions?: string[];
  /** Points where the papers or conditions differ (lenient cross-check); each keeps both citations. */
  differences?: Conflict[] | null;
  /** "Find papers" result: the papers list, no model answer. Only on kind "papers". */
  papers?: { title: string; year: number | null; venue: string | null; authors: string[];
             cited_by_count: number | null; doi: string | null; origin: string;
             url: string | null; pdf_url: string | null; score: number | null }[];
}
export interface ModelBreakdown {
  verified: number; purged: number;
  /** "answered" or "insufficient_source_evidence" */
  status?: string | null; notes?: string | null;
  claims: { text: string; quote: string; verified: boolean; reason: string; match_kind: string | null; chunk_ids: string[] }[];
}
/** Sources for an open-discovery question: uploads only, online papers only, or both. */
export type EvidenceScope = "uploads" | "api" | "both";

/** Research settings stored on a project at creation (see createProjectComplete). */
export interface ResearchSettings {
  evidence_scope: EvidenceScope;
  repo_ids: string[];
  panel: string;
  reasoning: string;
  /** Source categories the research may draw on (academic, standards, industry, manufacturer,
      commercial). Absent on older projects: every category is used. */
  categories?: string[];
  /** Scholarly providers the research may search (openalex, europepmc, crossref,
      semantic_scholar; unpaywall only resolves open-access PDFs). Google Scholar is never
      in this list — it has no official API. */
  providers?: string[];
}
/** A follow-up the project's saved sources did not cover: the client is told first, then asks again online. */
export interface NotInSavedSources { kind: "not_in_saved_sources"; note: string; saved_sources: number }
export interface ChatRow { id: string; title: string; created_at: string; updated_at: string; turns: number;
  /** 'research' for a work-package run thread, 'chat' (or absent) for a plain Ask chat. */
  kind?: "chat" | "research"; task_id?: string }
export interface Message {
  id: string; role: "user" | "assistant"; content: string; answer_kind: AnswerKind | null;
  top_similarity: number | null; created_at: string; final: AskResult | null;
}

export type SignalCategory = "trend" | "opportunity" | "risk";
export type SignalStatus = "new" | "dismissed" | "merged" | "promoted";
export type Confidence = "high" | "medium" | "low";
export interface Signal {
  id: string; category: SignalCategory; text: string; status: SignalStatus; confidence: Confidence;
  models_agree: boolean; source_count: number; merged_into: string | null; created_at: string;
}
export interface SignalEvidence {
  id: string; chunk_id: string; quote: string; model: string; match_kind: string | null; label: string;
  page_start: number | null; page_end: number | null; chunk_text: string; intact: boolean;
}
export interface SignalDetail extends Signal { status_reason: string | null; evidence: SignalEvidence[] }
export interface ScanResult { created: number; already_known: number; skipped: { category: string; reason: string }[] }

/** One AI-asked/answered question on the Canvas: from an Ask thread or a project chat. */
export interface CanvasQuestion {
  id: string; thread_id: string; title?: string | null; question: string; answer: string;
  source: "ask" | "chat"; created_at: string;
}
/** One proposed document update on the Canvas. Nothing is written until the user approves it. */
export interface CanvasProposal {
  summary: string; target: string; section_title?: string | null; proposed_text: string; apply_mode: string;
}
/** What GET /tasks/{id}/canvas returns: the work package's questions and the project's signals. */
export interface CanvasData { questions: CanvasQuestion[]; signals: Signal[]; }
export interface CanvasRecommendations { proposals: CanvasProposal[]; reason?: string | null; }
export type CanvasTrigger = { kind: "question" | "signal"; id: string };

export interface ConceptRow { id: string; title: string; status: string; created_at: string; evidence: number }
export interface ConceptEvidence {
  id: string; claim_text: string; quote: string; model: string; label: string; page_start: number | null; intact: boolean;
}
export interface Section { key: string; body: string; version: number }
export interface Rubric {
  human: Record<string, { average: number | null; raters: number; mine: number | null }>;
  evidence: { score: number; statements: number; sources: number; both_models: number; excluded_changed_sources: number };
  note: string;
}
export interface ConceptDetail {
  id: string; project_id: string; title: string; status: string; sections: Record<string, Section>;
  evidence: ConceptEvidence[]; rubric: Rubric;
}
export interface LensItem {
  text: string; models_agree: boolean;
  evidence: { quote: string; label: string; page_start: number | null; model: string; intact: boolean }[];
}
export type Lenses = Record<string, { status: string; items: LensItem[] }>;

export interface PipelineGate { name: string; passed: boolean; detail: string; overridable: boolean }
export interface Gates { stage: string; next: string | null; gates: PipelineGate[]; ready: boolean }
export interface Decision {
  id: string; action: string; from_stage: string; to_stage: string; reason: string; override: boolean;
  gates: PipelineGate[]; created_at: string;
}
export interface Board { order: string[]; stages: Record<string, { id: string; title: string; stage: string; status: string }[]> }

export interface Member { user_id: string; role: string; role_id: string | null; role_name: string | null; created_at: string }
/** A role a project defines for itself. Its level (viewer … owner) is what the access rules use. */
export interface ProjectRole { id: string; name: string; level: string; members: number }
export interface Members { you: string; members: Member[]; permissions: { capability: string; min_role: string }[] }
export interface AuditEntry { id: number; actor: string; action: string; target_type: string | null; target_id: string | null; detail: Record<string, unknown>; created_at: string }
export interface Usage {
  month_calls: number; monthly_call_budget: number | null; remaining: number | null;
  by_kind: { kind: string; operations: number; model_calls: number; chars_in: number; chars_out: number }[];
  by_user: { user_id: string; model_calls: number }[]; note: string;
}

export interface PresenceUser { user_id: string; section: string | null; last_seen: string }
export interface LockInfo { section: string; user_id: string; expires_at: string }
export interface CommentRow {
  id: string; parent_id: string | null; section: string | null; author: string; stance: "support" | "challenge" | "question" | "note";
  body: string; resolved: boolean; created_at: string;
}
export interface CommentsResp { comments: CommentRow[]; summary: Record<string, Record<string, number>>; note: string }

/* ---- Evidence Library (work package research: papers -> top 10 -> both models -> judge) ---- */
export type EvidenceStatus = "verified" | "pending";
export type EvidenceRunStatus = "not_started" | "queued" | "running" | "complete" | "failed" | "waiting";
/** Per-model draft breakdown (same shape as AskResult.models), present once the run stored its dual result
    (migration 026). Absent on runs made before that, and on runs that ended before the models were asked. */
export type EvidenceModelBreakdown = {
  verified: number; purged: number;
  status?: string | null; notes?: string | null;
  claims: { text: string; quote: string; verified: boolean; reason: string; match_kind: string | null; chunk_ids: string[] }[];
};
export type EvidenceModels = Partial<Record<"model_a" | "model_b", { label: string } & Partial<EvidenceModelBreakdown>>>;

export type EvidenceRun = {
  task_id: string;
  status: EvidenceRunStatus;
  question: string;
  statement: string | null;
  papers_read: number;
  models: EvidenceModels;
  error: string | null;
  references_added: boolean;
  started_at: string;
  finished_at: string | null;
  code?: string | null;
  work_package_title?: string | null;
  sources?: { papers: number; uploads: number };   // source register counts for this work package
  /** The cross-check summary when the models disagreed (null when they agreed, or no dual result stored). */
  disagreement?: Disagreement | null;
  /** The judge's verdict and raw replies (null when no dual result stored). */
  judge?: { verdict?: Record<string, unknown> | null; raw?: string[] } | null;
  /** Passage metadata for every chunk the stored drafts cite, keyed by chunk id. */
  chunks?: Record<string, ChunkMeta>;
  queries?: string[];
};

export type EvidenceItem = {
  id: string;
  evidence_id: string;            // "Evidence 001"
  task_id: string;
  work_package_code: string | null;
  work_package_title: string | null;
  claim_text: string;
  quote: string;
  status: EvidenceStatus;
  found_by: ("model_a" | "model_b")[];
  confirmed: boolean;
  chunk_ids: string[];
  source_id: string | null;
  source_title: string | null;
  doi: string | null;
  source_url: string | null;
  origin: string | null;
  pub_year: number | null;
  created_at: string | null;
  technology?: string | null;
  operating_conditions?: string | null;
  limitations?: string | null;
  relevance_note?: string | null;
  impact?: string | null;
  confidence?: string | null;
  source_category?: string | null;
};

export type EvidenceMeasurement = {
  text: string;                   // as written in the source: "480 °C", "$142k"
  value: number;
  unit: string;
  evidence_id: string | null;     // the evidence record it was found in
  work_package_code: string | null;
  source_title: string | null;
};

export type EvidenceLibrary = {
  summary: { total_sources: number; claims_supported: number; need_verification: number };
  models: EvidenceModels;
  runs: EvidenceRun[];
  items: EvidenceItem[];
  measurements?: EvidenceMeasurement[];
};

/* Gate report for one work package (GET /tasks/{id}/evidence/report) */
export type GateReport = {
  generated_at: string;
  work_package: { code: string | null; title: string | null; stage: string | null; due_date: string | null };
  research: { status: EvidenceRunStatus; statement: string | null; papers_read: number; error: string | null;
              started_at: string | null; finished_at: string | null };
  approval: { status: "not_recorded"; note: string };
  evidence: { total: number; verified: number; pending: number; items: EvidenceItem[] };
  measurements: EvidenceMeasurement[];
  sources: { title: string | null; doi: string | null; origin: string | null; year: number | null; url: string | null }[];
  audit: { at: string | null; action: string }[];
};

/* Refinement bar: proposed field changes, shown before anything is written */
export type RefineChange = {
  target: "project" | "work_package";
  work_package_id: string | null;
  field: string;
  value: string;
  from?: string;
};
export type RefineProposal = { reply: string; changes: RefineChange[] };

export type EvidenceFilter = { q?: string; work_package?: string; model?: string; status?: string };

export type EvidenceDetail = {
  item: EvidenceItem;
  passages: { chunk_id: string; source_title: string | null; page_start: number | null; page_end: number | null; sha256: string; text: string }[];
  statement: string | null;
  models: EvidenceModels;
};

/* ---- Full-research pipeline (run every work package in turn, then synthesise) ---- */
/** One work package's place in a pipeline run. "synthesis" is the closing step that pulls the
    finished work packages together; "waiting" means an earlier step has to finish first. */
export type PipelineStepStatus =
  | "queued" | "running" | "complete" | "failed" | "waiting" | "not_started" | "synthesis";
/** Counts keyed by name (search angle or source category), or a plain list of names. */
export type PipelineCounts = Record<string, number> | string[] | null;
/** The judge's verdict on one step, in whichever shape the server sends it. */
export type PipelineJudge =
  | string
  | {
      verdict?: Record<string, unknown> | string | null;
      statement?: string | null;
      summary?: string | null;
      raw?: string[];
    }
  | null;
export interface PipelineStep {
  /** The work package's research task; null only for a step with no work package behind it. */
  task_id: string | null;
  code: string | null;
  title: string;
  status: PipelineStepStatus;
  papers_read: number;
  findings: number;
  error: string | null;
  /** Search angles that found evidence for this step, with counts when the server knows them. */
  angles: PipelineCounts;
  /** Source categories read for this step, with counts when the server knows them. */
  categories: PipelineCounts;
  /** What Model A and Model B each found on this step (same shape as the evidence run's
      models). Absent until the step's dual-model run has stored its result. */
  models?: EvidenceModels | null;
  /** The judge's decision on the two models' findings for this step. */
  judge?: PipelineJudge;
  /** The cross-check closing statement for this step, when the server sends it separately. */
  statement?: string | null;
  /** The judge's statement for this step, as the pipeline status sends it. */
  judge_statement?: string | null;
  /** Which of the 7 research stages this step is on (1 Research Topic … 7 Evidence storage):
      {stage, label} from the server, or a number/stage key. Null/absent when it has not
      started — the panel then derives the stage from the step status. */
  current_stage?: number | string | { stage: number; label?: string } | null;
  /** Panel-of-models comparison rows for this step, when the server sends them.
      Until then the UI derives rows from the two models' stored claims. */
  comparison?: ModelComparisonRow[] | null;
}
export interface PipelineRun {
  id: string;
  /** queued / running while it works; complete / failed once it ends. Kept open so a new
      server-side state still renders instead of breaking the panel. */
  status: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  /** The work package running right now, while the pipeline is going. */
  current_task_id?: string | null;
  /** The draft decision report the synthesis step produced, once it exists. */
  decision_report_id?: string | null;
}
/** GET /projects/{id}/pipeline/status — pipeline is null when no full run has happened yet. */
export interface PipelineStatus { pipeline: PipelineRun | null; steps: PipelineStep[] }
/** POST /projects/{id}/pipeline/run (202) — the run that just started, with its steps. */
export interface PipelineRunResult { pipeline: PipelineRun; steps: PipelineStep[] }
/** POST /projects/{id}/work-packages/template — created/existing are counts (or the rows
    themselves); steps is the project's work packages after the template was applied. */
export interface TemplateWorkPackagesResult {
  created: number | unknown[];
  existing: number | unknown[];
  steps: PipelineStep[];
}
