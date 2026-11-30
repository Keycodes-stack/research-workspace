import type {
  AnswerKind, AskResult, ChunkMeta, Disagreement, EvidenceItem, EvidenceRun, ModelBreakdown,
} from "@/lib/types";

/**
 * The work package research run as a turn in its chat (see the chat page). The turn is derived from the
 * server's run record on every load, so leaving mid-run and coming back re-renders the same turn.
 *
 * The dual result (models / disagreement / chunks) is read defensively as unknown: the run endpoint carries
 * it once the run stored a dual result, and it is absent on older runs and on runs the models never reached
 * — those simply render without model sections or citation numbers, never invented ones.
 */

/** A run that is still going on the server: its turn is the live-steps block, polled every 4s. */
export function isRunActive(run: EvidenceRun | null | undefined): boolean {
  return run?.status === "queued" || run?.status === "running";
}

type DualExtras = { models?: unknown; disagreement?: unknown; chunks?: unknown };
const extras = (run: EvidenceRun): DualExtras => run as unknown as DualExtras;

const isRecord = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === "object" && !Array.isArray(v);
const strArray = (v: unknown): string[] =>
  Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];

/**
 * The run's models in ModelBreakdown shape: each model has its own claims with a verified flag. The plain
 * labels alone ({model_a: {label}}) carry no claims, so they are not a breakdown and render no model panel.
 */
export function runModels(run: EvidenceRun): AskResult["models"] {
  const raw = extras(run).models;
  if (!isRecord(raw)) return undefined;
  const out: Partial<Record<"model_a" | "model_b", ModelBreakdown>> = {};
  for (const key of ["model_a", "model_b"] as const) {
    const m = raw[key];
    if (!isRecord(m) || !Array.isArray(m.claims)) continue;
    out[key] = {
      verified: typeof m.verified === "number" ? m.verified : 0,
      purged: typeof m.purged === "number" ? m.purged : 0,
      status: typeof m.status === "string" ? m.status : null,
      notes: typeof m.notes === "string" ? m.notes : null,
      claims: m.claims.filter(isRecord).map((c) => ({
        text: typeof c.text === "string" ? c.text : "",
        quote: typeof c.quote === "string" ? c.quote : "",
        verified: c.verified === true,
        reason: typeof c.reason === "string" ? c.reason : "",
        match_kind: typeof c.match_kind === "string" ? c.match_kind : null,
        chunk_ids: strArray(c.chunk_ids),
      })),
    };
  }
  return Object.keys(out).length > 0 ? out : undefined;
}

function runDisagreement(run: EvidenceRun): Disagreement | null {
  const d = extras(run).disagreement;
  return isRecord(d) && Array.isArray(d.conflicts) ? (d as unknown as Disagreement) : null;
}

function runChunks(run: EvidenceRun): Record<string, ChunkMeta> {
  const c = extras(run).chunks;
  return isRecord(c) ? (c as Record<string, ChunkMeta>) : {};
}

/**
 * The run as an answer for AnswerCard, reused as-is: the judge-merged answer is the run's final claims —
 * the returned evidence items — with the run's statement, models and disagreement. `chunks` is whatever the
 * endpoint returned for refs (only the chunks the stored drafts cite); with no chunks map the claims render
 * with their quotes and no citation numbers, never invented refs.
 */
export function runToAskResult(run: EvidenceRun, items: EvidenceItem[]): AskResult {
  const disagreement = runDisagreement(run);
  const claims = items.map((it) => ({
    text: it.claim_text,
    chunk_ids: it.chunk_ids ?? [],
    quote: it.quote ?? "",
    conditions: null,
    confirmed: it.confirmed,
    match_kind: null,
    match_score: 0,
    seals: {} as Record<string, string>,
  }));
  const verified = items.filter((i) => i.confirmed).length;
  const kind: AnswerKind =
    disagreement && disagreement.conflicts.length > 0 ? "disagreement"
    : claims.length > 0 ? "consensus" : "insufficient_evidence";
  return {
    message_id: `run-${run.task_id}`,
    kind,
    reason: kind === "disagreement" ? "conflicting_claims"
      : claims.length > 0 ? "models_agree" : "no_verifiable_claims",
    content: run.statement ?? "",
    claims,
    disagreement,
    top_similarity: null,
    verification: { status: "complete", verified, purged: 0 },
    gate: { threshold: 0, top_similarity: null, passed: true, corrupt_chunks_dropped: 0, papers_read: run.papers_read },
    chunks: runChunks(run),
    models: runModels(run),
    statement: run.statement,
  };
}

/**
 * Run-first when the run started before the thread's first question — the common case, since the thread is
 * created for the run. A missing or unparsable timestamp falls back to run-first.
 */
export function runBeforeAsk(run: EvidenceRun, firstAskAt: string | null): boolean {
  if (!firstAskAt) return true;
  const r = Date.parse(run.started_at);
  const a = Date.parse(firstAskAt);
  if (Number.isNaN(r) || Number.isNaN(a)) return true;
  return r <= a;
}
