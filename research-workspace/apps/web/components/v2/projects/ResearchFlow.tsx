"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { V2 } from "@/lib/v2/routes";
import type { EvidenceModels, ModelComparisonRow } from "@/lib/types";

/**
 * The research flow and panel-of-models comparison sections for the
 * project page, in the old design language (rounded-[20px] card, #EDEDF0 border,
 * text-lg heading, rounded-md chips, blue accent). Every count and status here is
 * live data or an honest "not yet" — nothing is filled in for show.
 */

const CARD = "w-full rounded-[20px] border border-[#EDEDF0] bg-white p-5";
const H2 = "text-lg font-semibold text-[#101D37]";
const CHIP = "rounded-md px-2 py-1 text-xs font-medium";



export type FlowWorkPackage = {
  id: string; title: string; code: string | null; owner: string; department: string;
  status: string; sources: string; chatLabel: string; runLabel: string;
  chatDisabled: boolean; runDisabled: boolean;
  onChat: () => void; onRun: () => void;
};

/**
 * The ONE work-package list on the project page, in WP-1..WP-8 order, as a
 * table: package, responsible, status, sources, Chat / Start research buttons.
 * No flow list or second table repeats these packages.
 */
export function ResearchFlowPanel({ projectId, question, refreshKey = 0, packages, headerActions, children }: {
  projectId: string;
  question?: string;
  refreshKey?: number;
  packages?: FlowWorkPackage[] | null;
  headerActions?: ReactNode;
  children?: ReactNode;
}) {
  // refreshKey kept for callers; the table itself is live from `packages`.
  void refreshKey;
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
      {question?.trim() && <p className="mt-1 text-sm text-[#667085]">{question}</p>}
      {children}
      {packages === null || packages === undefined
        ? <p className="mt-4 text-sm text-[#667085]">Loading work packages…</p>
        : packages.length === 0
          ? <p className="mt-4 text-sm text-[#667085]">No work packages yet.</p>
          : <div className="mt-4 overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-[#EDEDF0] text-xs text-[#667085]">
                    <th className="px-2 py-2 font-medium first:pl-0">Work Package</th>
                    <th className="px-2 py-2 font-medium">Responsible</th>
                    <th className="px-2 py-2 font-medium">Status</th>
                    <th className="px-2 py-2 font-medium">Sources</th>
                    <th className="px-2 py-2 font-medium">Research</th>
                  </tr>
                </thead>
                <tbody>
                  {packages.map((wp, i) => (
                    <tr key={wp.id} className="border-b border-[#EDEDF0] last:border-0">
                      <td className="px-2 py-3 align-top first:pl-0">
                        <span className={`${CHIP} mr-2 bg-[#EFF4FF] font-semibold text-blue`}>{wp.code || `WP-${i + 1}`}</span>
                        <Link href={`${V2}/projects/${projectId}/work-packages/${wp.id}`}
                          className="font-semibold text-[#101D37] no-underline hover:text-blue">{wp.title}</Link>
                      </td>
                      <td className="px-2 py-3 align-top text-[#344054]">
                        {wp.owner}{wp.department ? <span className="block text-xs text-[#667085]">{wp.department}</span> : null}
                      </td>
                      <td className="px-2 py-3 align-top">
                        <span className={`${CHIP} ${statusCls(wp.status)}`}>{wp.status}</span>
                      </td>
                      <td className="px-2 py-3 align-top text-[#344054]">{wp.sources}</td>
                      <td className="px-2 py-3 align-top">
                        <span className="flex flex-wrap gap-2">
                          <button type="button" onClick={wp.onChat} disabled={wp.chatDisabled}
                            className="rounded-[10px] border border-[#EDEDF0] bg-white px-3 py-1.5 text-xs font-semibold text-[#101D37] disabled:opacity-60">{wp.chatLabel}</button>
                          <button type="button" onClick={wp.onRun} disabled={wp.runDisabled}
                            className="rounded-[10px] bg-blue px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-60">{wp.runLabel}</button>
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>}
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
