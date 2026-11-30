"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import TopBar from "@/components/v2/dashboard/TopBar";
import ProjectsPanel from "@/components/v2/dashboard/ProjectsPanel";
import { useProjects } from "@/components/v2/V2Frame";
import { api } from "@/lib/api";
import type { CanvasProposal, CanvasQuestion, CanvasTrigger, Signal } from "@/lib/types";
import { V2 } from "@/lib/v2/routes";

const CATEGORY_CLS: Record<string, string> = {
  trend: "bg-[#EFF8FF] text-[#175CD3]",
  opportunity: "bg-[#ECFDF3] text-[#027A48]",
  risk: "bg-[#FEF3F2] text-[#B42318]",
};

/**
 * Canvas view for one work package: the AI-asked/answered questions, the project's source signals,
 * and document-update proposals for a selected question or signal. Nothing is written to the
 * document until the user presses Approve on a proposal.
 */
export default function WorkPackageCanvas({ projectId, taskId }: { projectId: string; taskId: string }) {
  const router = useRouter();
  const { projects } = useProjects();
  const project = projects.find((p) => p.id === projectId || p.slug === projectId);
  const [title, setTitle] = useState("");
  const [questions, setQuestions] = useState<CanvasQuestion[] | null>(null);
  const [signals, setSignals] = useState<Signal[] | null>(null);
  const [loadError, setLoadError] = useState("");
  const [scanning, setScanning] = useState(false);
  const [scanError, setScanError] = useState("");
  const [signalBusy, setSignalBusy] = useState<string | null>(null);
  const [selected, setSelected] = useState<{ trigger: CanvasTrigger; label: string } | null>(null);
  const [proposals, setProposals] = useState<CanvasProposal[] | null>(null);
  const [recLoading, setRecLoading] = useState(false);
  const [recError, setRecError] = useState("");
  const [recReason, setRecReason] = useState("");
  const [applying, setApplying] = useState<number | null>(null);
  const [applyError, setApplyError] = useState("");
  const [appliedVersion, setAppliedVersion] = useState<number | null>(null);

  const loadCanvas = useCallback(async () => {
    try {
      const d = await api.canvas(taskId);
      // Newest question first.
      setQuestions([...d.questions].sort((a, b) => (b.created_at ?? "").localeCompare(a.created_at ?? "")));
      setSignals(d.signals);
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : "Could not load the canvas.");
    }
  }, [taskId]);

  useEffect(() => {
    let live = true;
    setLoadError("");
    void loadCanvas();
    api.task(taskId).then((t) => { if (live) setTitle(t.title); }).catch(() => { /* title stays blank */ });
    return () => { live = false; };
  }, [taskId, loadCanvas]);

  const scan = async () => {
    setScanning(true); setScanError("");
    try {
      await api.scanSignals(projectId, ["trend", "opportunity", "risk"]);
      await loadCanvas();
    } catch (e) {
      setScanError(e instanceof Error ? e.message : "The signal scan could not be started.");
    } finally { setScanning(false); }
  };

  const actOnSignal = async (signal: Signal, action: "dismiss" | "promote") => {
    setSignalBusy(signal.id);
    try {
      const res = await api.signalAction(signal.id, action);
      setSignals((rows) => (rows ?? []).map((s) =>
        s.id === signal.id ? { ...s, status: (res.status as Signal["status"]) ?? (action === "dismiss" ? "dismissed" : "promoted") } : s));
    } catch {
      // The signal stays as it was; the list is reloaded on the next visit.
    } finally { setSignalBusy(null); }
  };

  const suggest = async (trigger: CanvasTrigger, label: string) => {
    setSelected({ trigger, label });
    setProposals(null); setRecError(""); setRecReason(""); setApplyError(""); setAppliedVersion(null);
    setRecLoading(true);
    try {
      const res = await api.canvasRecommendations(taskId, trigger);
      setProposals(res.proposals);
      if (res.proposals.length === 0) setRecReason(res.reason ?? "No update was suggested for this item.");
    } catch (e) {
      setRecError(e instanceof Error ? e.message : "Suggestions could not be loaded.");
    } finally { setRecLoading(false); }
  };

  const approve = async (proposal: CanvasProposal, index: number) => {
    setApplying(index); setApplyError("");
    try {
      // A fresh version, read just before applying, so a stale document is refused, not overwritten.
      const doc = await api.workPackageDocument(taskId);
      const res = await api.canvasApply(taskId, proposal, doc.version);
      setProposals((ps) => (ps ?? []).filter((_, i) => i !== index));
      setAppliedVersion(res.version);
    } catch (e) {
      if ((e as { status?: number }).status === 409) {
        setApplyError("Document changed — reload and try again");
        void loadCanvas();
      } else {
        setApplyError(e instanceof Error ? e.message : "The update could not be applied.");
      }
    } finally { setApplying(null); }
  };

  const dismissProposal = (index: number) => {
    setProposals((ps) => (ps ?? []).filter((_, i) => i !== index));
  };

  const loading = questions === null && signals === null && !loadError;

  return <div className="flex min-w-0 flex-1">
    <ProjectsPanel activeId={projectId} showWorkPackages />
    <div className="flex min-w-0 flex-1 flex-col">
      <TopBar current="Canvas" trail={[
        { label: "Projects", href: `${V2}/projects` },
        { label: project?.name ?? "Project", href: `${V2}/projects/${projectId}` },
        { label: title || "Work package", href: `${V2}/projects/${projectId}/work-packages/${taskId}` },
      ]} />
      <main className="flex flex-col gap-5 px-4 pt-8 pb-16 sm:px-6 lg:px-10">
        <div>
          <p className="text-xs font-medium text-[#667085]">{project?.name ?? ""}</p>
          <h1 className="mt-1 text-2xl font-semibold tracking-[-0.02em] text-[#101D37] sm:text-3xl">
            {title ? `${title} — Canvas` : "Canvas"}
          </h1>
        </div>

        {loading ? <p className="text-sm text-[#667085]">Loading canvas…</p>
          : loadError ? <p role="alert" className="text-sm text-[#B42318]">{loadError}</p> : <>

          <section className="rounded-[20px] border border-[#EDEDF0] bg-white p-5">
            <h2 className="text-lg font-semibold text-[#101D37]">Questions</h2>
            {questions!.length === 0 ? <p className="mt-4 text-sm text-[#667085]">No questions yet</p> : <ul className="mt-4 flex flex-col gap-3">
              {questions!.map((q) => <li key={q.id} className="rounded-[14px] border border-[#EDEDF0] p-4">
                <p className="font-semibold text-[#101D37]">{q.title || q.question}</p>
                {q.title && <p className="mt-1 text-sm text-[#344054]">{q.question}</p>}
                <p className="mt-2 whitespace-pre-line text-sm text-[#344054]">{q.answer}</p>
                <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                  <span className="rounded-md border border-[#EDEDF0] px-2 py-1 text-[#344054]">{q.source === "ask" ? "Asked" : "Chat"}</span>
                  {q.created_at && <span className="text-[#667085]">{q.created_at}</span>}
                  <button type="button" onClick={() => void suggest({ kind: "question", id: q.id }, q.title || q.question)}
                    className="rounded-[10px] border border-[#EDEDF0] bg-white px-3 py-1.5 text-xs font-semibold text-[#101D37]">Suggest document update</button>
                </div>
              </li>)}
            </ul>}
          </section>

          <section className="rounded-[20px] border border-[#EDEDF0] bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-lg font-semibold text-[#101D37]">Source signals</h2>
              <button type="button" onClick={() => void scan()} disabled={scanning}
                className="rounded-[10px] bg-blue px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-60">{scanning ? "Scanning…" : "Scan for new signals"}</button>
            </div>
            {scanError && <p role="alert" className="mt-3 text-sm text-[#B42318]">{scanError}</p>}
            {signals!.length === 0 ? <p className="mt-4 text-sm text-[#667085]">No signals yet.</p> : <ul className="mt-4 flex flex-col gap-3">
              {signals!.map((s) => <li key={s.id} className="rounded-[14px] border border-[#EDEDF0] p-4">
                <p className="text-sm text-[#344054]">{s.text}</p>
                <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                  <span className={`rounded-md px-2 py-1 font-medium ${CATEGORY_CLS[s.category] ?? "bg-[#F2F4F7] text-[#475467]"}`}>{s.category}</span>
                  <span className="rounded-md border border-[#EDEDF0] px-2 py-1 text-[#344054]">Confidence: {s.confidence}</span>
                  <span className="rounded-md border border-[#EDEDF0] px-2 py-1 text-[#344054]">Status: {s.status}</span>
                  {s.status === "new" && <>
                    <button type="button" disabled={signalBusy === s.id}
                      onClick={() => void actOnSignal(s, "promote")}
                      className="rounded-[10px] border border-[#EDEDF0] bg-white px-3 py-1.5 text-xs font-semibold text-[#101D37] disabled:opacity-60">Promote</button>
                    <button type="button" disabled={signalBusy === s.id}
                      onClick={() => void actOnSignal(s, "dismiss")}
                      className="rounded-[10px] border border-[#EDEDF0] bg-white px-3 py-1.5 text-xs font-semibold text-[#101D37] disabled:opacity-60">Dismiss</button>
                  </>}
                  <button type="button" onClick={() => void suggest({ kind: "signal", id: s.id }, s.text)}
                    className="rounded-[10px] border border-[#EDEDF0] bg-white px-3 py-1.5 text-xs font-semibold text-[#101D37]">Suggest document update</button>
                </div>
              </li>)}
            </ul>}
          </section>

          <section className="rounded-[20px] border border-[#EDEDF0] bg-white p-5">
            <h2 className="text-lg font-semibold text-[#101D37]">Recommendations</h2>
            {!selected ? <p className="mt-4 text-sm text-[#667085]">Select a question or a signal above, then suggest a document update.</p>
              : recLoading ? <p className="mt-4 text-sm text-[#667085]">Loading suggestions…</p>
              : recError ? <p role="alert" className="mt-4 text-sm text-[#B42318]">{recError}</p>
              : proposals !== null && proposals.length === 0 ? <p className="mt-4 text-sm text-[#667085]">{recReason}</p>
              : <>
                <p className="mt-3 text-sm text-[#344054]">For: {selected.label}</p>
                <ul className="mt-4 flex flex-col gap-3">
                  {proposals!.map((p, i) => <li key={`${p.summary}-${i}`} className="rounded-[14px] border border-[#EDEDF0] p-4">
                    <p className="font-semibold text-[#101D37]">{p.summary}</p>
                    <p className="mt-1 text-xs text-[#667085]">Target: {p.section_title || p.target}</p>
                    <p className="mt-2 whitespace-pre-line text-sm text-[#344054]">{p.proposed_text}</p>
                    <div className="mt-3 flex flex-wrap gap-2">
                      <button type="button" disabled={applying !== null}
                        onClick={() => void approve(p, i)}
                        className="rounded-[10px] bg-blue px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-60">{applying === i ? "Applying…" : "Approve"}</button>
                      <button type="button" disabled={applying !== null}
                        onClick={() => dismissProposal(i)}
                        className="rounded-[10px] border border-[#EDEDF0] bg-white px-3 py-1.5 text-xs font-semibold text-[#101D37] disabled:opacity-60">Dismiss</button>
                    </div>
                  </li>)}
                </ul>
              </>}
            {appliedVersion !== null && <p className="mt-4 text-sm text-[#027A48]">
              Saved as version {appliedVersion}.{" "}
              {/* A button with router.push, not a Link: the Link here rendered the right href
                  (same as the working one on the work package overview) yet did not navigate after
                  approval in the live test, and no click interceptor, middleware or rewrite explains
                  it — so this uses the same imperative navigation the overview already relies on
                  after its own actions. */}
              <button type="button"
                onClick={() => router.push(`${V2}/projects/${projectId}/workspace/${taskId}`)}
                className="font-medium text-blue underline">Open workspace</button>
            </p>}
            {applyError && <p role="alert" className="mt-4 text-sm text-[#B42318]">{applyError}</p>}
          </section>
        </>}
      </main>
    </div>
  </div>;
}
