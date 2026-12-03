import type { Mode } from "./types";

export type ProjectWorkstream = {
  name: string;
  department: string;
  team: string;
  output: string;
  owner: string;
  reviewer: string;
  start: string;
  due: string;
  dependencies: string;
};

export type ProjectGate = {
  name: string;
  owner: string;
  approver: string;
  date: string;
  criteria: string;
  workstreams: string[];
};

export type ProjectRisk = {
  risk: string;
  owner: string;
  severity: string;
  response: string;
};

export type ProjectDraft = {
  mode: Mode;
  name: string;
  type: string;
  objective: string;
  background: string;
  governance: string;
  priority: string;
  programme: string;
  business_unit: string;
  start: string;
  target: string;
  in_scope: string;
  out_scope: string;
  deliverable: string;
  measures: string;
  assumptions: string;
  dependencies: string;
  sponsor: string;
  lead: string;
  departments: string[];
  team_mode: string;
  teams: string[];
  stakeholders: string;
  decision_notes: string;
  external_orgs: string;
  workstreams: ProjectWorkstream[];
  gates: ProjectGate[];
  risks: ProjectRisk[];
  no_risk_reason: string;
  approach: string;
  reporting: string;
  budget: string;
  currency: string;
  resources: string;
  controls_mode: string;
  visibility: string;
  classification: string;
  plan_editing: string;
  manage_access: string;
  approvals: string;
  change_authority: string;
  standards: string;
  quality_lead: string;
  gate_rule: string;
  reg_controls: string[];
  data_location: string;
  retention: string;
  /** Ids of the people chosen from the directory (sponsor, project lead, core team). */
  sponsor_id: string;
  lead_id: string;
  core_team_ids: string[];
  /** Spec 3.6: allow external partners to submit evidence. */
  external_partner_ingestion: boolean;
};

/* Option lists of the projects module (spec 3.3-3.7). The database and the API accept exactly these values. */
export const SPEC_OPTIONS = {
  type: ["Commercial Assessment", "Technical Feasibility", "Experimental Research", "Literature Review", "Comparative Technology Assessment"],
  governance: ["Standard", "Strict / Regulated", "Lightweight"],
  priority: ["High", "Medium", "Low"],
  approach: ["Stage-Gate", "Agile / Sprints", "Hybrid"],
  reporting: ["Weekly", "Bi-weekly", "Monthly"],
  classification: ["Public", "Internal", "Confidential", "Restricted / Classified"],
  data_location: ["EU (Frankfurt)", "US (N. Virginia)", "APAC (Singapore)"],
  retention: ["3 Years", "5 Years", "10 Years", "Indefinite"],
  // The spec names no currency list; these are the common ones, and the database accepts any ISO 4217 code.
  currency: ["USD", "EUR", "GBP", "MYR", "SGD"],
  // The spec lists these five departments as the assignable choices.
  departments: ["Research & Development", "Commercial / Marketing", "Finance & Cost Modeling", "Regulatory Affairs", "Manufacturing & Operations"],
} as const;

export const EMPTY_PROJECT_DRAFT: ProjectDraft = {
  mode: "open_discovery",
  name: "", type: "", objective: "", background: "", sponsor_id: "", lead_id: "", core_team_ids: [],
  governance: "Standard", priority: "High", programme: "", business_unit: "",
  start: "", target: "", in_scope: "", out_scope: "", deliverable: "", measures: "",
  assumptions: "", dependencies: "", sponsor: "", lead: "", departments: [], team_mode: "Assign participating teams now",
  teams: [], stakeholders: "", decision_notes: "", external_orgs: "", workstreams: [], gates: [], risks: [], no_risk_reason: "",
  approach: "", reporting: "", budget: "", currency: "USD", resources: "",
  controls_mode: "Controlled", visibility: "Project members only", classification: "Confidential",
  plan_editing: "Project lead and admins", manage_access: "Project lead and admins",
  approvals: "Department reviewers, then project lead", change_authority: "Sponsor and project lead",
  standards: "", quality_lead: "", gate_rule: "Sponsor and accountable reviewers", reg_controls: [],
  data_location: "APAC (Singapore)", retention: "5 Years", external_partner_ingestion: false,
};

export const PROJECT_SECTIONS = ["Charter", "Organization", "Delivery", "Controls", "Review", "Sources"] as const;
export type ProjectQuestion = {
  header: string;
  question: string;
  multi_select: boolean;
  options: { label: string; description?: string }[];
};
export type IntakeResponse = {
  patch: Partial<ProjectDraft>;
  reply: string;
  questions: ProjectQuestion[];
  done: boolean;
  model: string;
};

/** One setup question the user answered in the wizard, kept so the project is created with its
 *  setup Q&A (stored server-side as a "Project setup" chat thread, shown on the canvas). */
export type IntakeQA = { question: string; answer: string };

/** Parse the wizard's submitted answers back into pairs. QuestionCard submits one block per
 *  question, "Q: <question>\nA: <answer>", blocks joined by a blank line. Only pairs with both
 *  a question and an answer survive — an unanswered question is never stored. */
export function parseIntakeAnswers(text: string): IntakeQA[] {
  const out: IntakeQA[] = [];
  for (const block of text.split(/\n\s*\n/)) {
    const match = /^Q: (.*)\nA: (.*)$/s.exec(block.trim());
    if (!match) continue;
    const question = match[1].trim();
    const answer = match[2].trim();
    if (question && answer) out.push({ question, answer });
  }
  return out;
}

export type RiskLevel = "Low" | "Medium" | "High";
/** First AI assessment of a project, saved with the project in meta.insights. */
export type ProjectInsights = {
  summary: string;
  recommendation: string;
  feasibility: number;
  stats: { label: string; value: string }[];
  risks: { risk: string; likelihood: RiskLevel; impact: RiskLevel; mitigation: string; owner: string }[];
  questions: string[];
  nextSteps: string[];
  model: string;
  generatedAt: string;
};

/** Accept only a well-formed assessment (projects saved before this feature have none). */
export function asInsights(raw: unknown): ProjectInsights | null {
  if (!raw || typeof raw !== "object") return null;
  const f = raw as Partial<ProjectInsights>;
  if (typeof f.summary !== "string" || typeof f.feasibility !== "number") return null;
  return {
    summary: f.summary,
    recommendation: typeof f.recommendation === "string" ? f.recommendation : "",
    feasibility: f.feasibility,
    stats: Array.isArray(f.stats) ? f.stats : [],
    risks: Array.isArray(f.risks) ? f.risks : [],
    questions: Array.isArray(f.questions) ? f.questions.filter((x): x is string => typeof x === "string") : [],
    nextSteps: Array.isArray(f.nextSteps) ? f.nextSteps.filter((x): x is string => typeof x === "string") : [],
    model: typeof f.model === "string" ? f.model : "",
    generatedAt: typeof f.generatedAt === "string" ? f.generatedAt : "",
  };
}

/* Limits for every charter text box. They mirror services/ai/app/routes_tasks.py (_INTAKE_TEXT, _LIST_TEXT,
 * _OBJECT_LISTS): the browser stops typing and pasting at these lengths, and the server rejects anything longer. */
export const FIELD_LIMITS: Record<string, number> = {
  name: 120, type: 80, objective: 1200, background: 1200, governance: 80, priority: 30, programme: 120,
  business_unit: 120, start: 10, target: 10, in_scope: 1200, out_scope: 1200, deliverable: 500, measures: 800,
  assumptions: 800, dependencies: 800, sponsor: 120, lead: 120, team_mode: 80, stakeholders: 800,
  no_risk_reason: 500, decision_notes: 800, external_orgs: 500, approach: 50, reporting: 50, budget: 80,
  currency: 8, resources: 800, controls_mode: 80, visibility: 80, classification: 40, plan_editing: 80,
  manage_access: 80, approvals: 120, change_authority: 100, standards: 500, quality_lead: 120, gate_rule: 100,
  data_location: 120, retention: 200,
};
/** Per-item limits of list fields (departments, teams, quality checks) and the maximum number of items. */
export const LIST_LIMITS: Record<string, { item: number; max: number }> = {
  departments: { item: 100, max: 12 }, teams: { item: 160, max: 12 }, reg_controls: { item: 120, max: 12 },
  core_team_ids: { item: 40, max: 50 },
};
/** Row limits for workstreams, gates and risks: per-field length and maximum row count. */
export const ROW_LIMITS = {
  workstreams: { max: 8, fields: { name: 140, department: 100, team: 120, output: 300, owner: 120, reviewer: 120, start: 10, due: 10, dependencies: 300 } },
  gates: { max: 8, fields: { name: 140, owner: 120, approver: 120, date: 10, criteria: 500 } },
  risks: { max: 12, fields: { risk: 300, owner: 120, severity: 20, response: 500 } },
} as const;

/** Total size cap for the charter JSON the wizard sends as `charter` in POST /projects/complete.
 *  Mirrors services/ai/app/routes_tasks.py ProjectCompleteIn._bounded_charter (100_000). The wizard's
 *  own per-field limits allow a charter of ~52k, so the old 40k cap rejected drafts the wizard itself
 *  produces; 100k gives headroom and the charter is stored as JSONB (no DB size limit). */
export const CHARTER_JSON_MAX_CHARS = 100_000;

/** Dates the setup assistant writes in words ("30 June 2027", "June 2027") are usable dates, not
 *  over-long text: the length check below skips date fields entirely, and the wizard normalises
 *  them to ISO when it can (see parseLenientDate). An unparseable date is dropped by the server
 *  instead of blocking the save, so a bad date can never stop a project being created. */
const DATE_FIELDS = new Set(["start", "target", "due", "date"]);

const MONTH_NUMBERS: Record<string, number> = {
  january: 1, jan: 1, february: 2, feb: 2, march: 3, mar: 3, april: 4, apr: 4, may: 5,
  june: 6, jun: 6, july: 7, jul: 7, august: 8, aug: 8, september: 9, sep: 9, sept: 9,
  october: 10, oct: 10, november: 11, nov: 11, december: 12, dec: 12,
};

/** Read a date however it was written and return ISO YYYY-MM-DD, or null when it cannot be read.
 *  Mirrors services/ai/app/routes_tasks.py _parse_lenient_date: ISO first, then "30 June 2027",
 *  "June 2027" (1st of the month), "2027-06", "30/06/2027", "2027/06/30". */
export function parseLenientDate(value: string): string | null {
  const text = value.trim();
  if (!text) return null;
  const valid = (y: number, m: number, d: number): string | null => {
    const dt = new Date(Date.UTC(y, m - 1, d));
    if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== m - 1 || dt.getUTCDate() !== d) return null;
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${y}-${pad(m)}-${pad(d)}`;
  };
  let match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  if (match) return valid(+match[1], +match[2], +match[3]);
  match = /^(\d{1,2}) ([A-Za-z]+) (\d{4})$/.exec(text);
  if (match) {
    const month = MONTH_NUMBERS[match[2].toLowerCase()];
    return month ? valid(+match[3], month, +match[1]) : null;
  }
  match = /^([A-Za-z]+) (\d{4})$/.exec(text);
  if (match) {
    const month = MONTH_NUMBERS[match[1].toLowerCase()];
    return month ? valid(+match[2], month, 1) : null;
  }
  match = /^(\d{4})-(\d{2})$/.exec(text);
  if (match) return valid(+match[1], +match[2], 1);
  match = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(text);
  if (match) return valid(+match[3], +match[2], +match[1]);
  match = /^(\d{4})\/(\d{1,2})\/(\d{1,2})$/.exec(text);
  if (match) return valid(+match[1], +match[2], +match[3]);
  return null;
}

/** Normalise every date in a draft to ISO when it can be read; an unparseable one is left as-is
 *  (the server drops it, never blocks). Normalising here also makes the date inputs show the
 *  value instead of going blank on a human date. */
export function normalizeDraftDates(draft: ProjectDraft): ProjectDraft {
  const normalise = (value: string) => parseLenientDate(value) ?? value;
  return {
    ...draft,
    start: normalise(draft.start),
    target: normalise(draft.target),
    workstreams: draft.workstreams.map((w) => ({ ...w, start: normalise(w.start), due: normalise(w.due) })),
    gates: draft.gates.map((g) => ({ ...g, date: normalise(g.date) })),
  };
}

/** Human-readable list of charter values longer than their limits (empty when everything fits). */
export function charterOverLimits(draft: ProjectDraft): string[] {
  const problems: string[] = [];
  for (const [key, limit] of Object.entries(FIELD_LIMITS)) {
    if (DATE_FIELDS.has(key)) continue;
    const value = draft[key as keyof ProjectDraft];
    if (typeof value === "string" && value.trim().length > limit) problems.push(`${key} (${value.trim().length} of ${limit} characters)`);
  }
  for (const [key, { item, max }] of Object.entries(LIST_LIMITS)) {
    const list = draft[key as keyof ProjectDraft] as string[];
    if (list.length > max) problems.push(`${key} (${list.length} of at most ${max})`);
    if (list.some((x) => x.trim().length > item)) problems.push(`${key} (an item is over ${item} characters)`);
  }
  for (const [key, { max, fields }] of Object.entries(ROW_LIMITS)) {
    const rows = draft[key as keyof ProjectDraft] as unknown as Record<string, string>[];
    if (rows.length > max) problems.push(`${key} (${rows.length} of at most ${max})`);
    for (const row of rows) {
      for (const [name, limit] of Object.entries(fields)) {
        if (DATE_FIELDS.has(name)) continue;
        const value = row[name];
        if (typeof value === "string" && value.trim().length > limit) problems.push(`${key}.${name} (${value.trim().length} of ${limit} characters)`);
      }
    }
  }
  // Total size: every field can be within its own limit while the charter JSON as a whole still
  // exceeds what the server accepts — flag it here so the wizard blocks Create instead of 422ing.
  const charterJsonLength = JSON.stringify(draft).length;
  if (charterJsonLength > CHARTER_JSON_MAX_CHARS) problems.push(`charter (${charterJsonLength} of at most ${CHARTER_JSON_MAX_CHARS} characters)`);
  return problems;
}

/** A value the AI can leave empty: nothing, blank text, or a list whose items are all empty (including object rows). */
export function isBlankValue(v: unknown): boolean {
  if (v === undefined || v === null) return true;
  if (typeof v === "string") return v.trim() === "";
  if (Array.isArray(v)) return v.every(isBlankValue);
  if (typeof v === "object") return Object.values(v as Record<string, unknown>).every(isBlankValue);
  return false;
}

/** Merges the AI's patch into the draft. Empty values are skipped, so they never overwrite text and are never tagged
 *  as AI suggested. suggestedKeys lists only the fields that received a value. */
export function applyIntakePatch(
  draft: ProjectDraft,
  patch: Partial<ProjectDraft>,
  protectedKeys: readonly string[] = [],
): { draft: ProjectDraft; suggestedKeys: string[] } {
  const next: Record<string, unknown> = { ...draft };
  const suggestedKeys: string[] = [];
  for (const [key, value] of Object.entries(patch)) {
    if (isBlankValue(value) || protectedKeys.includes(key)) continue;
    next[key] = value;
    suggestedKeys.push(key);
  }
  return { draft: next as ProjectDraft, suggestedKeys };
}
