"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import type { EvidenceRun } from "@/lib/types";
import { api } from "@/lib/api";
import { V2 } from "@/lib/v2/routes";

const CHIP: Record<string, { label: string; cls: string }> = {
  not_started: { label: "Not started", cls: "bg-[#F2F4F7] text-[#344054]" },
  queued: { label: "Queued", cls: "bg-[#F2F4F7] text-[#344054]" },
  running: { label: "Researching…", cls: "bg-[#EFF8FF] text-[#1849A9]" },
  complete: { label: "Complete", cls: "bg-[#ECFDF3] text-[#067647]" },
  failed: { label: "Failed", cls: "bg-[#FEF3F2] text-[#B42318]" },
  waiting: { label: "Waiting for sources", cls: "bg-[#FFFAEB] text-[#B54708]" },
};

const fmtStarted = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleString();
};

/**
 * Research runs for one project, on Home. The project id comes from the
 * ?project= parameter a Run / Run again click lands here with — never from
 * Home's Ask project list, which only holds open-discovery projects while a
 * run's project may be closed-repository. The just-started run (?running=)
 * is highlighted. A running row shows an indeterminate spinner, never a
 * determinate bar. While a run is active the card also polls its live steps
 * (GET /tasks/{id}/evidence/progress) every 4s and shows the latest one under
 * the row — e.g. "Two models are reading 10 papers...". The poll also returns
 * the paper counts the run genuinely knows: while papers are being stored
 * (open discovery) the row shows a real percent, papers done of papers total;
 * while the models read, the total is known but no per-paper done exists, so
 * no percent is shown rather than a faked one. Once a run finishes, polling
 * stops and the complete/failed display stays.
 * The heading follows the runs, never the arrival: "Research running" while any
 * run is active, "Research complete" once the highlighted run (or every shown
 * run) has finished, "Research failed" for a failed highlight. The "just
 * started" tag is only for a run that is still active; a finished highlight
 * shows when it finished instead, so the card never claims a completed run
 * is still going.
 */
export default function RunStatusCard({
  projectId,
  highlightTaskId,
  runs,
  loading,
  error,
  onRetry,
}: {
  projectId: string;
  highlightTaskId: string | null;
  runs: EvidenceRun[];
  loading: boolean;
  error: string | null;
  onRetry: (taskId: string) => void;
}) {
  // Latest live step and paper counts per active run, keyed by task id. Polled every 4s while
  // a run is queued/running; a failed step poll leaves the last shown step in place (the 4s run poll in Home still reports status). No polling at all
  // once every run has finished — the complete/failed display stays as-is.
  const [live, setLive] = useState<Record<string, { step: string; done: number | null; total: number | null }>>({});
  const activeIds = runs
    .filter((r) => r.status === "queued" || r.status === "running")
    .map((r) => r.task_id)
    .join(",");
  useEffect(() => {
    if (!activeIds) return;
    const ids = activeIds.split(",");
    let alive = true;
    const tick = async () => {
      for (const id of ids) {
        try {
          const r = await api.taskProgress(id);
          if (alive && r.steps.length > 0) {
            setLive((prev) => ({
              ...prev,
              [id]: { step: r.steps[r.steps.length - 1], done: r.papers_done ?? null, total: r.papers_total ?? null },
            }));
          }
        } catch {
          // ignore: the next tick retries, and the run poll still shows status
        }
      }
    };
    void tick();
    const timer = setInterval(() => void tick(), 4000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [activeIds]);

  // The heading is the runs' state, not the way Home was reached: a run that
  // finished still shows its final state, it never keeps saying "running".
  const highlightedRun = runs.find((r) => r.task_id === highlightTaskId);
  const anyActive = runs.some((r) => r.status === "queued" || r.status === "running");
  const heading = anyActive
    ? "Research running"
    : highlightedRun?.status === "complete" || (runs.length > 0 && runs.every((r) => r.status === "complete"))
      ? "Research complete"
      : highlightedRun?.status === "failed"
        ? "Research failed"
        : "Research status";

  return (
    <section aria-label={heading} className="rounded-[20px] border border-[#EDEDF0] bg-white p-5">
      <h2 className="text-base leading-[1.5] font-medium tracking-[-0.02em] text-[#101D37]">{heading}</h2>
      {error && <p role="alert" className="mt-2 text-sm text-[#B42318]">{error}</p>}
      {loading && <p className="mt-2 text-sm text-body">Loading research status…</p>}
      {!loading && runs.length === 0 && (
        <p className="mt-2 text-sm text-body">No research runs for this project yet.</p>
      )}
      {runs.length > 0 && (
        <ul className="mt-3 flex flex-col gap-3">
          {runs.map((run) => {
            const chip = CHIP[run.status] ?? CHIP.not_started;
            const active = run.status === "queued" || run.status === "running";
            const highlighted = run.task_id === highlightTaskId;
            const step = live[run.task_id];
            // Percent of papers stored, only while the backend knows both counts; null while the models read
            // (done is null then), before retrieval picks papers, or when the total is 0 — so no faked
            // percent is ever shown. Formula: Math.round(100 * papers_done / papers_total).
            const pct =
              step && step.done !== null && step.total !== null && step.total > 0
                ? Math.round((step.done / step.total) * 100)
                : null;
            return (
              <li
                key={run.task_id}
                className={`rounded-[14px] border p-4 ${highlighted ? "border-[#98A2B3]" : "border-[#EDEDF0]"}`}
              >
                <div className="flex flex-wrap items-center gap-2">
                  {active && (
                    <span aria-hidden className="size-3.5 animate-spin rounded-full border-2 border-[#D0D5DD] border-t-[#1849A9]" />
                  )}
                  <p className="font-semibold text-[#101D37]">
                    {run.code ? `${run.code} · ` : ""}{run.work_package_title ?? "Work package"}
                  </p>
                  <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${chip.cls}`}>{chip.label}</span>
                  {highlighted && active && <span className="text-xs text-body">· just started</span>}
                  {highlighted && !active && run.finished_at && fmtStarted(run.finished_at) && (
                    <span className="text-xs text-body">· finished {fmtStarted(run.finished_at)}</span>
                  )}
                </div>
                {fmtStarted(run.started_at) && (
                  <p className="mt-1 text-xs text-body">Started {fmtStarted(run.started_at)}</p>
                )}
                {!active && run.finished_at && fmtStarted(run.finished_at) && (
                  <p className="mt-1 text-xs text-body">Finished {fmtStarted(run.finished_at)}</p>
                )}
                {active && step && (
                  <p role="status" className="mt-1 text-sm text-body">
                    {step.step}
                    {pct !== null && <span className="font-semibold text-[#101D37]"> · {pct}%</span>}
                  </p>
                )}
                {run.status === "complete" && (
                  <p className="mt-1 text-sm text-body">
                    {run.papers_read} papers read{run.statement ? ` · ${run.statement}` : ""}
                  </p>
                )}
                {run.status === "failed" && (
                  <div className="mt-2 flex flex-wrap items-center gap-3">
                    <p className="text-sm text-[#B42318]">{run.error || "The research failed."}</p>
                    <button
                      type="button"
                      onClick={() => onRetry(run.task_id)}
                      className="rounded-[10px] bg-blue px-3 py-1.5 text-xs font-semibold text-white"
                    >
                      Retry
                    </button>
                  </div>
                )}
                <Link
                  href={`${V2}/projects/${projectId}/evidence?work_package=${run.task_id}`}
                  className="mt-2 inline-block text-sm font-medium text-blue"
                >
                  View evidence →
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
