"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import SourceSelection from "@/components/v2/projects/SourceSelection";
import { api, httpStatusOf } from "@/lib/api";
import type { PipelineStatus } from "@/lib/types";

/** The standard feasibility set the template endpoint adds (kept in step with the server). */
export const STANDARD_WORK_PACKAGES = 6;
/** The extended set: the standard 6 plus Standards & Qualification and UAE Supply Chain. */
export const EXTENDED_WORK_PACKAGES = 8;
export type TemplateKey = "feasibility6" | "feasibility8";
const TEMPLATE_OPTIONS: { key: TemplateKey; label: string; detail: string }[] = [
  { key: "feasibility6", label: "6 work packages", detail: "The standard feasibility set." },
  {
    key: "feasibility8",
    label: "8 work packages",
    detail: "With Standards & Qualification + UAE Supply Chain & Localization.",
  },
];


const chip = "rounded-md bg-[#F2F4F7] px-2 py-1 text-xs font-medium text-[#475467]";
const calmNote = "rounded-[10px] border border-[#EDEDF0] bg-[#FAFAFA] px-3 py-2 text-sm text-[#344054]";

/** created/existing from the template endpoint, as a count either way it arrives. */
function asCount(value: number | unknown[]): number | null {
  if (typeof value === "number") return value;
  if (Array.isArray(value)) return value.length;
  return null;
}

const timeLabel = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";

/** Full research: one button runs every work package in turn, then synthesis. Status is one line; the packages themselves are listed once, in the flow above. */
export default function PipelinePanel({ projectId, workPackageCount, onChanged }: {
  projectId: string;
  /** How many work packages the project has; null while the overview is still loading them. */
  workPackageCount: number | null;
  /** Reload the overview's own data (work packages, research runs) after the pipeline changes it. */
  onChanged: () => void;
}) {
  const router = useRouter();
  const [data, setData] = useState<PipelineStatus | null>(null);
  const [loadError, setLoadError] = useState("");
  const [starting, setStarting] = useState(false);
  const [addingTemplate, setAddingTemplate] = useState(false);
  const [template, setTemplate] = useState<TemplateKey>("feasibility6");
  const [note, setNote] = useState("");
  // The action behind the calm note, so its "Try again" repeats exactly that action.
  const [retry, setRetry] = useState<null | "load" | "run" | "template">(null);

  const load = useCallback(async () => {
    try {
      setData(await api.pipelineStatus(projectId));
      setLoadError("");
      setRetry((r) => (r === "load" ? null : r));
    } catch {
      setLoadError("The research status could not be loaded just now.");
      setRetry("load");
    }
  }, [projectId]);
  useEffect(() => { void load(); }, [load]);

  const pipeline = data?.pipeline ?? null;
  const steps = data?.steps ?? [];
  // The pipeline row drives the run state. Step states only count while a pipeline exists and
  // has not ended, so a single work package researched on its own never looks like a full run,
  // and a finished pipeline never keeps polling on a stale step.
  const pipelineEnded = pipeline?.status === "complete" || pipeline?.status === "failed";
  const active = starting
    || pipeline?.status === "queued" || pipeline?.status === "running"
    || (!!pipeline && !pipelineEnded
      && steps.some((s) => s.status === "queued" || s.status === "running" || s.status === "synthesis"));

  // Poll while a run is going; stop as soon as it ends and refresh the page data once.
  // onChanged goes through a ref: the overview re-renders on its own 4-second evidence poll,
  // and a fresh callback identity must not keep resetting this 5-second timer.
  const onChangedRef = useRef(onChanged);
  onChangedRef.current = onChanged;
  const wasActive = useRef(false);
  useEffect(() => {
    if (active) {
      wasActive.current = true;
      const timer = setInterval(() => void load(), 5000);
      return () => clearInterval(timer);
    }
    if (wasActive.current) {
      wasActive.current = false;
      onChangedRef.current();
      router.refresh();
    }
  }, [active, load, router]);

  const run = async () => {
    setNote("");
    setRetry(null);
    setStarting(true);
    try {
      const result = await api.pipelineRun(projectId);
      setData({ pipeline: result.pipeline, steps: result.steps ?? [] });
    } catch (e) {
      if (httpStatusOf(e) === 409) {
        // A run is already going (started here or elsewhere): show its live status instead.
        setNote("Research is already running for this project.");
        await load();
      } else {
        setNote("The research could not be started just now.");
        setRetry("run");
      }
    } finally {
      setStarting(false);
    }
  };

  const addTemplate = async () => {
    setNote("");
    setRetry(null);
    setAddingTemplate(true);
    try {
      const result = await api.addTemplateWorkPackages(projectId, template);
      if (result.steps) setData((d) => ({ pipeline: d?.pipeline ?? null, steps: result.steps }));
      const created = asCount(result.created);
      setNote(created === 0
        ? "Those work packages are already on this project."
        : "The work packages were added. You can rename or remove any of them.");
      onChanged();
      void load();
    } catch {
      setNote("The work packages could not be added just now.");
      setRetry("template");
    } finally {
      setAddingTemplate(false);
    }
  };

  const retryAction = retry === "run" ? run : retry === "template" ? addTemplate : load;
  const completeCount = steps.filter((s) => s.status === "complete").length;
  // The template choice stays available until the extended 8 are on the project, so a
  // project that started with the standard 6 can still add the two extra packages.
  const showTemplate = workPackageCount !== null && workPackageCount < EXTENDED_WORK_PACKAGES;
  const runDisabled = active || workPackageCount === null || workPackageCount === 0;
  const currentStep = steps.find((s) => s.status === "running" || s.status === "synthesis");

  return <section className="w-full rounded-[20px] border border-[#EDEDF0] bg-white p-5">
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="min-w-0">
        <h2 className="text-lg font-semibold text-[#101D37]">Full research</h2>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {showTemplate && <>
          <div role="radiogroup" aria-label="Work package template" className="flex flex-wrap gap-2">
            {TEMPLATE_OPTIONS.map((option) => (
              <button key={option.key} type="button" role="radio" aria-checked={template === option.key}
                onClick={() => setTemplate(option.key)} disabled={addingTemplate || active}
                className={`rounded-[10px] border px-3 py-2 text-left disabled:opacity-60 ${
                  template === option.key
                    ? "border-blue bg-[#EFF4FF]"
                    : "border-[#EDEDF0] bg-white"}`}>
                <span className="block text-sm font-semibold text-[#101D37]">{option.label}</span>
              </button>
            ))}
          </div>
          <button type="button" onClick={() => void addTemplate()} disabled={addingTemplate || active}
            className="rounded-[10px] border border-[#EDEDF0] bg-white px-4 py-2.5 text-sm font-semibold text-[#101D37] disabled:opacity-60">
            {addingTemplate ? "Adding…" : template === "feasibility8"
              ? "Add 8 work packages" : "Add standard 6 work packages"}
          </button>
        </>}
        <button type="button" onClick={() => void run()} disabled={runDisabled}
          className="rounded-[10px] bg-blue px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-60">
          {active ? "Research running..." : pipeline ? "Run full research again" : "Run full research"}
        </button>
      </div>
    </div>

    {workPackageCount === 0 && <p className="mt-3 text-sm text-[#667085]">
Add work packages first, then run the full research.
    </p>}
    {pipeline && <p className="mt-3 flex flex-wrap items-center gap-2 text-sm text-[#667085]">
      <span>
        {active
          ? `Running since ${timeLabel(pipeline.started_at)}${currentStep ? ` — ${currentStep.title}` : ""}.`
          : pipeline.finished_at
            ? `Last run finished ${timeLabel(pipeline.finished_at)}.`
            : `Last run started ${timeLabel(pipeline.started_at)}.`}
      </span>
      {steps.length > 0 && <span className={chip}>{completeCount} of {steps.length} complete</span>}
    </p>}
    {!active && pipeline?.error && <p className={`${calmNote} mt-3`}>
The last run did not finish everything. Run it again to retry.
    </p>}
    {loadError && <p className={`${calmNote} mt-3`}>
      {loadError} <button type="button" className="ml-2 font-semibold" onClick={() => void load()}>Try again</button>
    </p>}
    {note && <p className={`${calmNote} mt-3`}>
      {note}
      {retry && retry !== "load" && <button type="button" className="ml-2 font-semibold" onClick={() => void retryAction()}>Try again</button>}
    </p>}

    {data === null && !loadError && <p className="mt-3 text-sm text-[#667085]">Loading research status…</p>}

    <SourceSelection projectId={projectId} />
  </section>;
}
