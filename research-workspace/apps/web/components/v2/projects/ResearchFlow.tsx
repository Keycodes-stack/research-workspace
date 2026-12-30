"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type {
  DecisionReport, EvidenceModels, ModelComparisonRow, PipelineStep,
} from "@/lib/types";

/**
 * The research flow, panel-of-models comparison and capabilities sections for the
 * project page, in the old design language (rounded-[20px] card, #EDEDF0 border,
 * text-lg heading, rounded-md chips, blue accent). Every count and status here is
 * live data or an honest "not yet" — nothing is filled in for show.
 */

const CARD = "w-full rounded-[20px] border border-[#EDEDF0] bg-white p-5";
const H2 = "text-lg font-semibold text-[#101D37]";
const CHIP = "rounded-md px-2 py-1 text-xs font-medium";

/** The six standard work packages and what each one is for (the flow visual). */
const FLOW: { code: string; title: string; purpose: string; match: RegExp }[] = [
  { code: "WP1", title: "Literature & Technology Research", purpose: "Discover technologies and evidence.", match: /literature/i },
  { code: "WP2", title: "Technical Feasibility", purpose: "Evaluate technical suitability.", match: /technical/i },
  { code: "WP3", title: "Manufacturing Feasibility", purpose: "Assess UAE production capabilities.", match: /manufacturing/i },
  { code: "WP4", title: "Commercial & Economic Analysis", purpose: "Evaluate financial viability.", match: /commercial|economic/i },
  { code: "WP5", title: "Risk & Compliance Assessment", purpose: "Identify risks and qualification barriers.", match: /risk|compliance/i },
  { code: "WP6", title: "Decision & Continuous Monitoring", purpose: "Consolidate evidence and determine the feasibility recommendation.", match: /decision|monitoring/i },
];

const STEP_STATUS: Record<string, { label: string; cls: string }> = {
  complete: { label: "Complete", cls: "bg-[#ECFDF3] text-[#067647]" },
  running: { label: "Running now", cls: "bg-[#EFF4FF] text-blue" },
  synthesis: { label: "Synthesis running", cls: "bg-[#EFF4FF] text-blue" },
  queued: { label: "Waiting in queue", cls: "bg-[#F2F4F7] text-[#475467]" },
  waiting: { label: "Waiting", cls: "bg-[#FFFAEB] text-[#B54708]" },
  failed: { label: "Did not finish", cls: "bg-[#F2F4F7] text-[#475467]" },
  not_started: { label: "Not started", cls: "bg-[#F2F4F7] text-[#475467]" },
};

const DECISIONS: { key: string; label: string; detail: string; cls: string }[] = [
  { key: "go", label: "GO", detail: "Proceed", cls: "border-[#A6F4C5] bg-[#ECFDF3] text-[#067647]" },
  { key: "conditional_go", label: "CONDITIONAL", detail: "More validation", cls: "border-[#FEDF89] bg-[#FFFAEB] text-[#B54708]" },
  { key: "no_go", label: "NO-GO", detail: "Do not proceed", cls: "border-blue bg-[#EFF4FF] text-blue" },
];

const Arrow = () => (
  <div aria-hidden="true" className="flex justify-center py-1 text-sm text-[#98A2B3]">↓</div>
);

/**
 * Page-4 flow visual: Research Question, then WP1–WP6 in order with each work
 * package's live status, WP6 carrying the GO / CONDITIONAL / NO-GO options with
 * the current recommendation highlighted only when a decision report exists.
 */
export function ResearchFlowPanel({ projectId, question, refreshKey = 0 }: {
  projectId: string;
  /** The project's research question / objective, shown at the top of the flow. */
  question?: string;
  refreshKey?: number;
}) {
  const [steps, setSteps] = useState<PipelineStep[]>([]);
  const [report, setReport] = useState<DecisionReport | null>(null);
  useEffect(() => {
    let live = true;
    api.pipelineStatus(projectId)
      .then((d) => { if (live) setSteps(d.steps ?? []); })
      .catch(() => { if (live) setSteps([]); });
    api.decision(projectId)
      .then((d) => { if (live) setReport(d.report); })
      .catch(() => { if (live) setReport(null); });
    return () => { live = false; };
  }, [projectId, refreshKey]);

  const statusFor = (flow: (typeof FLOW)[number], index: number) => {
    const step = steps.find((s) => flow.match.test(s.title)) ?? steps[index];
    if (!step) return { label: "Not started", cls: STEP_STATUS.not_started.cls };
    return STEP_STATUS[step.status] ?? { label: step.status, cls: STEP_STATUS.not_started.cls };
  };
  // Work packages beyond the standard six (the 8-package set) join the flow after WP5,
  // before the decision step, with their own live status.
  const extraSteps = steps.filter(
    (s) => !FLOW.some((f) => f.match.test(s.title)),
  );
  const recommendation = report?.recommendation ?? null;

  const flowCard = (code: string, title: string, purpose: string, status: { label: string; cls: string }) => (
    <div className="rounded-[14px] border border-[#EDEDF0] bg-white p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className={`${CHIP} bg-[#EFF4FF] font-semibold text-blue`}>{code}</span>
        <span className="text-sm font-semibold text-[#101D37]">{title}</span>
        <span className={`${CHIP} ml-auto ${status.cls}`}>{status.label}</span>
      </div>
      <p className="mt-1 text-sm text-[#667085]">{purpose}</p>
    </div>
  );

  return (
    <section className={CARD}>
      <h2 className={H2}>Research flow</h2>
      <div className="mt-4">
        <div className="rounded-[14px] border border-[#EDEDF0] bg-[#FAFAFA] p-4 text-center">
          <p className="text-sm font-semibold text-[#101D37]">Research Question</p>
          <p className="mt-1 text-sm text-[#667085]">
            {question?.trim() || "The question this project's work packages answer, in order."}
          </p>
        </div>
        {FLOW.slice(0, 5).map((flow, i) => (
          <div key={flow.code}>
            <Arrow />
            {flowCard(flow.code, flow.title, flow.purpose, statusFor(flow, i))}
          </div>
        ))}
        {extraSteps.map((step, i) => (
          <div key={step.task_id ?? `${step.title}-${i}`}>
            <Arrow />
            {flowCard(
              step.code || `WP${6 + i}`,
              step.title,
              "Extra work package on this project.",
              STEP_STATUS[step.status] ?? { label: step.status, cls: STEP_STATUS.not_started.cls },
            )}
          </div>
        ))}
        <Arrow />
        <div className="rounded-[14px] border border-[#EDEDF0] bg-white p-4">
          <div className="flex flex-wrap items-center gap-2">
            <span className={`${CHIP} bg-[#EFF4FF] font-semibold text-blue`}>WP6</span>
            <span className="text-sm font-semibold text-[#101D37]">Decision &amp; Continuous Monitoring</span>
            <span className={`${CHIP} ml-auto ${statusFor(FLOW[5], 5).cls}`}>
              {statusFor(FLOW[5], 5).label}
            </span>
          </div>
          <p className="mt-1 text-sm text-[#667085]">
            Consolidate evidence and determine the feasibility recommendation.
          </p>
          <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-3">
            {DECISIONS.map((d) => {
              const current = recommendation === d.key;
              return (
                <div
                  key={d.key}
                  aria-current={current ? "true" : undefined}
                  className={`rounded-[10px] border px-3 py-2.5 text-center ${
                    current ? d.cls : "border-[#EDEDF0] bg-white text-[#98A2B3]"
                  }`}
                >
                  <p className={`text-sm font-semibold ${current ? "" : "text-[#667085]"}`}>{d.label}</p>
                  <p className="text-xs">{d.detail}</p>
                  {current && <p className="mt-0.5 text-xs font-medium">Current recommendation</p>}
                </div>
              );
            })}
          </div>
          {!recommendation && (
            <p className="mt-2 text-xs text-[#667085]">
              No recommendation yet — it appears here when the decision report is written.
            </p>
          )}
        </div>
        <p className="mt-3 text-center text-xs text-[#667085]">
          Continuous monitoring operates across all work packages, not just at the final decision stage.
        </p>
      </div>
    </section>
  );
}

/**
 * Comparison rows derived from the two models' stored claims until the server
 * sends its own: a claim is "Identified" for a model when that model stored it
 * (same text, or citing the same source passages); evidence status follows the
 * quote check each claim already went through. Nothing is invented — a model
 * with no matching claim shows "—".
 */
export function comparisonRowsFromModels(models: EvidenceModels | null | undefined): ModelComparisonRow[] {
  const a = models?.model_a?.claims ?? [];
  const b = models?.model_b?.claims ?? [];
  if (a.length === 0 && b.length === 0) return [];
  const norm = (t: string) => t.trim().toLowerCase().replace(/\s+/g, " ");
  const sameClaim = (
    x: { text: string; chunk_ids: string[] },
    y: { text: string; chunk_ids: string[] },
  ) => norm(x.text) === norm(y.text)
    || (x.chunk_ids.length > 0 && x.chunk_ids.some((id) => y.chunk_ids.includes(id)));
  const rows: ModelComparisonRow[] = [];
  const usedB = new Set<number>();
  for (const claim of a) {
    const j = b.findIndex((other, idx) => !usedB.has(idx) && sameClaim(claim, other));
    if (j >= 0) usedB.add(j);
    const other = j >= 0 ? b[j] : null;
    rows.push({
      topic: claim.text,
      model_a: "Identified",
      model_b: other ? "Identified" : "—",
      evidence_status: claim.verified && other?.verified
        ? "Supported by both models"
        : claim.verified || other?.verified
          ? "Verify sources"
          : "Unsupported — removed by the quote check",
    });
  }
  b.forEach((claim, idx) => {
    if (usedB.has(idx)) return;
    rows.push({
      topic: claim.text,
      model_a: "—",
      model_b: "Identified",
      evidence_status: claim.verified ? "Verify sources" : "Unsupported — removed by the quote check",
    });
  });
  return rows;
}

/** Panel-of-models comparison table: topic | Model A | Model B | Evidence status. */
export function ModelComparisonTable({ rows, title = "Panel of models — comparison" }: {
  rows: ModelComparisonRow[];
  title?: string;
}) {
  if (rows.length === 0) return null;
  return (
    <div className="mt-4">
      <h3 className="text-sm font-semibold text-[#101D37]">{title}</h3>
      <p className="mt-1 text-xs text-[#667085]">
        Both models answer the same research question from the same sources; claims are
        matched against the source passages, not just each other.
      </p>
      <div className="mt-2 overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead>
            <tr className="border-b border-[#EDEDF0] text-xs text-[#667085]">
              <th className="px-2 py-2 font-medium first:pl-0">Topic</th>
              <th className="px-2 py-2 font-medium">Model A</th>
              <th className="px-2 py-2 font-medium">Model B</th>
              <th className="px-2 py-2 font-medium">Evidence status</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i} className="border-b border-[#EDEDF0] last:border-0">
                <td className="px-2 py-2.5 align-top font-medium text-[#101D37] first:pl-0">{row.topic}</td>
                <td className="px-2 py-2.5 align-top text-[#344054]">{row.model_a}</td>
                <td className="px-2 py-2.5 align-top text-[#344054]">{row.model_b}</td>
                <td className="px-2 py-2.5 align-top">
                  <span className={`${CHIP} ${
                    /both/i.test(row.evidence_status)
                      ? "bg-[#ECFDF3] text-[#067647]"
                      : /unsupported|removed/i.test(row.evidence_status)
                        ? "bg-[#F2F4F7] text-[#475467]"
                        : "bg-[#FFFAEB] text-[#B54708]"
                  }`}>
                    {row.evidence_status}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

type Capability = { title: string; detail: string; status: string };

/**
 * What the system is doing on this project, capability by capability, each with
 * its live count or status from the monitoring, evidence and decision data.
 * A capability with no data yet says so instead of showing a made-up number.
 */
export function CapabilitiesPanel({ projectId, refreshKey = 0 }: {
  projectId: string;
  refreshKey?: number;
}) {
  const [caps, setCaps] = useState<Capability[] | null>(null);
  const [entities, setEntities] = useState<string[]>([]);
  useEffect(() => {
    let live = true;
    const settle = <T,>(p: Promise<T>) => p.catch(() => null);
    void Promise.all([
      settle(api.monitoring(projectId)),
      settle(api.projectEvidence(projectId)),
      settle(api.decision(projectId)),
    ]).then(([monitoring, evidence, decision]) => {
      if (!live) return;
      const categories = monitoring?.source_categories ?? {};
      const sourceTotal = Object.values(categories).reduce((sum, n) => sum + n, 0);
      const categoryCount = Object.values(categories).filter((n) => n > 0).length;
      const items = evidence?.items ?? [];
      const technologies = [...new Set(items.map((i) => i.technology).filter(Boolean))] as string[];
      const sources = [...new Set(items.map((i) => i.source_title).filter(Boolean))] as string[];
      const packages = [...new Set(items.map((i) => i.work_package_title).filter(Boolean))] as string[];
      setEntities([
        ...technologies.map((t) => `Technology: ${t}`),
        ...packages.map((t) => `Work package: ${t}`),
        ...sources.slice(0, 8).map((t) => `Source: ${t}`),
      ]);
      const report = decision?.report ?? null;
      setCaps([
        {
          title: "Continuous Research Intelligence",
          detail: "New evidence is watched for and turned into review signals.",
          status: monitoring
            ? `${monitoring.counts.total} signal${monitoring.counts.total === 1 ? "" : "s"} · ${monitoring.counts.unread} unread`
            : "Not available yet",
        },
        {
          title: "Evidence Verification Engine",
          detail: "Every claim is checked against the source text before it counts.",
          status: evidence
            ? `${evidence.summary.claims_supported} claims supported · ${evidence.summary.need_verification} need verification`
            : "Not available yet",
        },
        {
          title: "Research Knowledge Graph",
          detail: "Technologies, work packages and sources linked through the evidence.",
          status: items.length > 0
            ? `${technologies.length} technologies · ${packages.length} work packages · ${sources.length} sources linked`
            : "No linked evidence yet",
        },
        {
          title: "Multi-source Intelligence",
          detail: "Academic, standards, industry, manufacturer and commercial sources together.",
          status: sourceTotal > 0
            ? `${sourceTotal} sources across ${categoryCount} categor${categoryCount === 1 ? "y" : "ies"}`
            : "No sources collected yet",
        },
        {
          title: "Decision Intelligence",
          detail: "Go, conditional go or no-go, with the evidence behind it.",
          status: report
            ? `${{ go: "GO", conditional_go: "Conditional GO", no_go: "NO-GO" }[report.recommendation] ?? report.recommendation} · ${report.status === "approved" ? "approved" : "draft, needs human approval"}`
            : "No decision report yet",
        },
        {
          title: "Continuous Monitoring",
          detail: "Monitoring runs across all work packages, not just at the decision stage.",
          status: monitoring
            ? monitoring.settings.enabled
              ? `Automatic check every ${monitoring.settings.interval_hours} hours`
              : "Automatic check is off"
            : "Not available yet",
        },
      ]);
    });
    return () => { live = false; };
  }, [projectId, refreshKey]);

  return (
    <section className={CARD}>
      <h2 className={H2}>Capabilities</h2>
      <p className="mt-1 text-sm text-[#667085]">
        What the system is doing on this project, with the live count behind each capability.
      </p>
      {caps === null ? (
        <p className="mt-4 text-sm text-[#667085]">Loading capabilities…</p>
      ) : (
        <ul className="mt-4 grid w-full grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {caps.map((cap) => (
            <li key={cap.title} className="rounded-[14px] border border-[#EDEDF0] bg-white p-4">
              <p className="text-sm font-semibold text-[#101D37]">{cap.title}</p>
              <p className="mt-1 text-sm text-[#667085]">{cap.detail}</p>
              <p className="mt-2 text-xs font-medium text-[#344054]">{cap.status}</p>
              {cap.title === "Research Knowledge Graph" && entities.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {entities.slice(0, 10).map((entity) => (
                    <span key={entity} className={`${CHIP} bg-[#F2F4F7] text-[#475467]`}>{entity}</span>
                  ))}
                  {entities.length > 10 && (
                    <span className={`${CHIP} bg-[#F2F4F7] text-[#475467]`}>
                      +{entities.length - 10} more linked
                    </span>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
