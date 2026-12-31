"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { V2 } from "@/lib/v2/routes";
import { api } from "@/lib/api";
import type {
  DecisionReport, EvidenceModels, ModelComparisonRow,
} from "@/lib/types";

/**
 * The research flow and panel-of-models comparison sections for the
 * project page, in the old design language (rounded-[20px] card, #EDEDF0 border,
 * text-lg heading, rounded-md chips, blue accent). Every count and status here is
 * live data or an honest "not yet" — nothing is filled in for show.
 */

const CARD = "w-full rounded-[20px] border border-[#EDEDF0] bg-white p-5";
const H2 = "text-lg font-semibold text-[#101D37]";
const CHIP = "rounded-md px-2 py-1 text-xs font-medium";

const DECISIONS: { key: string; label: string; detail: string; cls: string }[] = [
  { key: "go", label: "GO", detail: "Proceed", cls: "border-[#A6F4C5] bg-[#ECFDF3] text-[#067647]" },
  { key: "conditional_go", label: "CONDITIONAL", detail: "More validation", cls: "border-[#FEDF89] bg-[#FFFAEB] text-[#B54708]" },
  { key: "no_go", label: "NO-GO", detail: "Do not proceed", cls: "border-blue bg-[#EFF4FF] text-blue" },
];

const Arrow = () => (
  <div aria-hidden="true" className="flex justify-center py-1 text-sm text-[#98A2B3]">↓</div>
);

export type FlowWorkPackage = {
  id: string; title: string; code: string | null; owner: string; department: string;
  status: string; sources: string; chatLabel: string; runLabel: string;
  chatDisabled: boolean; runDisabled: boolean;
  onChat: () => void; onRun: () => void;
};

/**
 * The ONE work-package list on the project page: research question, then each
 * package in flow order with its status and Chat / Run buttons, decision
 * options at the end. No second table repeats these packages.
 */
export function ResearchFlowPanel({ projectId, question, refreshKey = 0, packages, headerActions, children }: {
  projectId: string;
  question?: string;
  refreshKey?: number;
  packages?: FlowWorkPackage[] | null;
  headerActions?: ReactNode;
  children?: ReactNode;
}) {
  const [report, setReport] = useState<DecisionReport | null>(null);
  useEffect(() => {
    let live = true;
    api.decision(projectId)
      .then((d) => { if (live) setReport(d.report); })
      .catch(() => { if (live) setReport(null); });
    return () => { live = false; };
  }, [projectId, refreshKey]);
  const recommendation = report?.recommendation ?? null;
  const statusCls = (status: string) =>
    status === "Complete" ? "bg-[#ECFDF3] text-[#067647]"
    : status === "In Progress" ? "bg-[#EFF4FF] text-blue"
    : "bg-[#F2F4F7] text-[#475467]";

  return (
    <section className={CARD}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className={H2}>Work Packages</h2>
        {headerActions}
      </div>
      {children}
      <div className="mt-4">
        {question?.trim() && (
          <div className="rounded-[14px] border border-[#EDEDF0] bg-[#FAFAFA] p-4 text-center">
            <p className="text-sm font-semibold text-[#101D37]">Research Question</p>
            <p className="mt-1 text-sm text-[#667085]">{question}</p>
          </div>
        )}
        {packages === null || packages === undefined
          ? <p className="mt-4 text-sm text-[#667085]">Loading work packages…</p>
          : packages.length === 0
            ? <p className="mt-4 text-sm text-[#667085]">No work packages yet.</p>
            : packages.map((wp, i) => (
              <div key={wp.id}>
                <Arrow />
                <div className="rounded-[14px] border border-[#EDEDF0] bg-white p-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={`${CHIP} bg-[#EFF4FF] font-semibold text-blue`}>{wp.code || `WP${i + 1}`}</span>
                    <Link href={`${V2}/projects/${projectId}/work-packages/${wp.id}`}
                      className="text-sm font-semibold text-[#101D37] no-underline hover:text-blue">{wp.title}</Link>
                    <span className={`${CHIP} ml-auto ${statusCls(wp.status)}`}>{wp.status}</span>
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2 text-xs text-[#667085]">
                    <span>{wp.owner}{wp.department ? ` · ${wp.department}` : ""}</span>
                    <span>{wp.sources}</span>
                    <span className="ml-auto flex gap-2">
                      <button type="button" onClick={wp.onChat} disabled={wp.chatDisabled}
                        className="rounded-[10px] border border-[#EDEDF0] bg-white px-3 py-1.5 text-xs font-semibold text-[#101D37] disabled:opacity-60">{wp.chatLabel}</button>
                      <button type="button" onClick={wp.onRun} disabled={wp.runDisabled}
                        className="rounded-[10px] bg-blue px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-60">{wp.runLabel}</button>
                    </span>
                  </div>
                </div>
              </div>
            ))}
        {recommendation && <>
          <Arrow />
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            {DECISIONS.map((d) => {
              const current = recommendation === d.key;
              return (
                <div key={d.key} aria-current={current ? "true" : undefined}
                  className={`rounded-[10px] border px-3 py-2.5 text-center ${current ? d.cls : "border-[#EDEDF0] bg-white text-[#98A2B3]"}`}>
                  <p className={`text-sm font-semibold ${current ? "" : "text-[#667085]"}`}>{d.label}</p>
                  <p className="text-xs">{d.detail}</p>
                  {current && <p className="mt-0.5 text-xs font-medium">Current recommendation</p>}
                </div>
              );
            })}
          </div>
        </>}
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
