"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import TopBar from "@/components/v2/dashboard/TopBar";
import ProjectsPanel from "@/components/v2/dashboard/ProjectsPanel";
import { useProjects } from "@/components/v2/V2Frame";
import AssessmentCard from "@/components/v2/projects/AssessmentCard";
import AttachmentGallery from "@/components/v2/projects/AttachmentGallery";
import NewWorkPackage from "@/components/v2/projects/NewWorkPackage";
import PipelinePanel from "@/components/v2/projects/PipelinePanel";
import { CapabilitiesPanel, ResearchFlowPanel } from "@/components/v2/projects/ResearchFlow";
import FinalDocumentPanel from "@/components/v2/projects/FinalDocument";
import RefinementBar from "@/components/v2/projects/RefinementBar";
import { GATE_STATUSES, STATUS_CLS, Stat, charterOf, dateLabel, priorityChip, projectText } from "@/components/v2/projects/overviewShared";
import { api, httpStatusOf } from "@/lib/api";
import { researchChatThreadId } from "@/lib/v2/researchChat";
import { asInsights } from "@/lib/projectIntake";
import { workPackage, type WorkPackage } from "@/lib/workPackages";
import type { DecisionGate, GateStatus, Project, TaskRow } from "@/lib/types";
import { V2 } from "@/lib/v2/routes";

export default function ProjectOverview({ id }: { id: string }) {
  const router = useRouter();
  const { projects, loading, error } = useProjects();
  // null until the first response: the table starts empty, so "0 Work Packages" / "No work packages yet"
  // before the response arrives is a false empty, not an empty project.
  const [tasks, setTasks] = useState<TaskRow[] | null>(null);
  const [tasksError, setTasksError] = useState("");
  const [signalCount, setSignalCount] = useState<number | null>(null);
  const [gates, setGates] = useState<DecisionGate[]>([]);
  const [gateError, setGateError] = useState("");
  const project: Project | undefined = projects.find((p) => p.id === id || p.slug === id);
  const [downloadError, setDownloadError] = useState("");
  const download = () => { setDownloadError(""); api.downloadProjectDocument(id).catch((e) => setDownloadError(e instanceof Error ? e.message : "Could not create the Word document.")); };

  // Source register counts per work package (papers selected, documents uploaded), shown in the table below.
  const [sourceCounts, setSourceCounts] = useState<Record<string, { papers: number; uploads: number }>>({});
  // Research status per work package, and the source counts. Failures leave the table working (dashes).
  const [runStatus, setRunStatus] = useState<Record<string, string>>({});
  const [researchError, setResearchError] = useState("");
  // false until the first evidence response: before then the Research button must not offer "Start research"
  // for a work package whose research already finished.
  const [runsLoaded, setRunsLoaded] = useState(false);
  const loadRuns = async () => {
    try {
      const d = await api.projectEvidence(id);
      setSourceCounts(Object.fromEntries(d.runs.filter((r) => r.sources).map((r) => [r.task_id, r.sources!])));
      setRunStatus(Object.fromEntries(d.runs.map((r) => [r.task_id, r.status])));
    } catch {
      setSourceCounts({});
    } finally {
      setRunsLoaded(true);
    }
  };
  useEffect(() => { void loadRuns(); }, [id, tasks]);
  const researching = Object.values(runStatus).some((s) => s === "queued" || s === "running");
  useEffect(() => {
    if (!researching) return;
    const timer = setInterval(() => void loadRuns(), 4000);
    return () => clearInterval(timer);
  }, [researching]);
  // Set from the click until the status refresh shows the run, so the button cannot be pressed twice.
  const [starting, setStarting] = useState<Record<string, boolean>>({});
  const startResearch = async (taskId: string) => {
    setResearchError("");
    setStarting((s) => ({ ...s, [taskId]: true }));
    // The thread comes FIRST: a run with no thread is invisible in the UI, and a close, crash or
    // network drop between the run start and the thread insert used to orphan a live run with no way
    // back to it. If no thread can be found or created, no run is started at all.
    // `starting` stays set until navigation so the button cannot be pressed twice while the run starts.
    let threadId: string;
    try {
      threadId = await researchChatThreadId(taskId, (tasks ?? []).find((t) => t.id === taskId)?.title);
    } catch (e) {
      // No thread, so no run was started: stay here and show why, do not navigate anywhere.
      setResearchError(e instanceof Error ? e.message : "The research chat could not be opened.");
      setStarting((s) => ({ ...s, [taskId]: false }));
      return;
    }
    try {
      await api.runTaskEvidence(taskId);
    } catch (e) {
      // A 409 means the run is already going: open its chat, which is the thread just found or created.
      if (httpStatusOf(e) === 409) {
        router.push(`${V2}/projects/${id}/ask/${threadId}`);
        return;
      }
      // The run did not start: stay here and show why, do not navigate anywhere.
      setResearchError(e instanceof Error ? e.message : "The research could not be started.");
      setStarting((s) => ({ ...s, [taskId]: false }));
      return;
    }
    // The run is now going on the server: open the work package's research chat, same browser tab.
    router.push(`${V2}/projects/${id}/ask/${threadId}`);
  };
  // Open a work package's research chat WITHOUT starting a run: the same thread Run again uses
  // (reused when it exists, created empty otherwise). Set per work package until navigation, so the
  // button cannot be pressed twice while the chat opens.
  const [opening, setOpening] = useState<Record<string, boolean>>({});
  const openChat = async (taskId: string) => {
    setResearchError("");
    setOpening((o) => ({ ...o, [taskId]: true }));
    try {
      const threadId = await researchChatThreadId(taskId, (tasks ?? []).find((t) => t.id === taskId)?.title);
      router.push(`${V2}/projects/${id}/ask/${threadId}`);
    } catch (e) {
      // No thread, so no run was started either: stay here and show why, do not navigate anywhere.
      setResearchError(e instanceof Error ? e.message : "The research chat could not be opened.");
      setOpening((o) => ({ ...o, [taskId]: false }));
    }
  };
  const researchLabel = (status: string | undefined) =>
    status === "queued" || status === "running" ? "Researching…"
      : status === "complete" ? "Run again" : status === "failed" ? "Retry" : "Start research";

  /**
   * What the table shows for a work package. The task row itself never changes when its research finishes
   * (its status is the approval state: draft until a lead scientist approves it, and flipping it to
   * "complete" would lock the sources and block approval — see PUT /tasks/{id}/sources), so the research
   * run's status is the source of truth here: a finished run is Complete, a running one In Progress.
   */
  const displayStatus = (wp: WorkPackage) => {
    const s = runStatus[wp.id];
    if (s === "complete") return "Complete";
    if (s === "queued" || s === "running") return "In Progress";
    if (s === "failed") return "Failed";
    return wp.status;
  };

  // Old links opened a work package as ?work_package=<task id> on this page. That view now lives at its own route.
  useEffect(() => {
    const wp = new URLSearchParams(window.location.search).get("work_package");
    if (wp) window.location.replace(`${V2}/projects/${id}/work-packages/${wp}`);
  }, [id]);

  const reloadTasks = () => {
    api.tasks(id).then(setTasks).catch((e) => setTasksError(e instanceof Error ? e.message : "Could not load work packages."));
  };
  // Bumped when the pipeline changes the project (template added, run finished) so the final
  // judge document section re-reads the decision report and appears once synthesis has run.
  const [finalDocKey, setFinalDocKey] = useState(0);
  const reloadAfterPipeline = () => { reloadTasks(); setFinalDocKey((k) => k + 1); };

  // AI-suggested work packages for this project. Suggestions are only listed here; nothing is
  // created until the user adds one (or all) — each Add calls the same createWorkPackage as the form.
  const [suggestions, setSuggestions] = useState<{ title: string; brief: string }[] | null>(null);
  const [suggestReply, setSuggestReply] = useState("");
  const [suggesting, setSuggesting] = useState(false);
  const [suggestError, setSuggestError] = useState("");
  const [adding, setAdding] = useState<Record<number, boolean>>({});
  const [addingAll, setAddingAll] = useState(false);
  const suggest = async () => {
    setSuggestError("");
    setSuggesting(true);
    try {
      const d = await api.suggestWorkPackages(id);
      setSuggestions(d.suggestions ?? []);
      setSuggestReply(d.reply ?? "");
    } catch (e) {
      setSuggestError(e instanceof Error ? e.message : "Could not suggest work packages.");
    } finally {
      setSuggesting(false);
    }
  };
  const addSuggestion = async (index: number) => {
    const s = suggestions?.[index];
    if (!s) return;
    setSuggestError("");
    setAdding((a) => ({ ...a, [index]: true }));
    try {
      await api.createWorkPackage(id, { title: s.title, brief: s.brief || undefined });
      setSuggestions((prev) => (prev ? prev.filter((_, i) => i !== index) : prev));
      reloadTasks();
    } catch (e) {
      setSuggestError(e instanceof Error ? e.message : "Could not add the work package.");
    } finally {
      setAdding((a) => ({ ...a, [index]: false }));
    }
  };
  const addAllSuggestions = async () => {
    if (!suggestions || suggestions.length === 0) return;
    setSuggestError("");
    setAddingAll(true);
    try {
      // Sequential: each create is its own call, and a failure stops the rest so the user sees which one failed.
      const added: number[] = [];
      for (let i = 0; i < suggestions.length; i++) {
        await api.createWorkPackage(id, { title: suggestions[i].title, brief: suggestions[i].brief || undefined });
        added.push(i);
      }
      setSuggestions((prev) => (prev ? prev.filter((_, i) => !added.includes(i)) : prev));
      reloadTasks();
    } catch (e) {
      setSuggestError(e instanceof Error ? e.message : "Could not add the work packages.");
    } finally {
      setAddingAll(false);
    }
  };

  useEffect(() => {
    let live = true;
    api.tasks(id).then((rows) => { if (live) setTasks(rows); }).catch((e) => { if (live) setTasksError(e instanceof Error ? e.message : "Could not load work packages."); });
    api.signals(id).then((rows) => { if (live) setSignalCount(rows.length); }).catch(() => { if (live) setSignalCount(null); });
    api.projectGates(id).then((rows) => { if (live) setGates(rows); }).catch(() => { if (live) setGates([]); });
    return () => { live = false; };
  }, [id]);

  const changeGate = async (gateId: string, status: GateStatus) => {
    setGateError("");
    try {
      await api.setGateStatus(id, gateId, status);
      setGates(await api.projectGates(id));
    } catch (e) {
      setGateError(e instanceof Error ? e.message : "The gate status could not be saved.");
    }
  };

  const departments = Array.isArray(charterOf(project?.meta).departments)
    ? (charterOf(project?.meta).departments as unknown[]).filter((x): x is string => typeof x === "string") : [];
  const text = (key: string) => projectText(project?.meta, key);
  const insights = asInsights(project?.meta?.insights);
  const packages: WorkPackage[] = (tasks ?? []).map(workPackage);
  const priority = priorityChip(text("priority"));
  /**
   * ONE definition for the header numbers, the same derivation GET /projects already uses
   * (list_projects): a finished run counts 100, the rest keep their stored progress, averaged
   * over the work packages; null (shown as "—") when there are none yet or the runs have not
   * loaded — before the first evidence response the stored values stand, never a guess.
   * Sources is the same count the table below shows per work package: attached + retrieved
   * papers (task_sources, per work package), summed here. It is NOT the Knowledge Library
   * count (GET /projects/{id}/sources counts in_library rows only): wizard-attached papers are
   * stored with in_library=false, so the header read 0 for 2 attached papers, and after the run
   * it read 10 library papers while the work package reported 12 attached + retrieved.
   */
  const projectProgress = tasks === null || !runsLoaded || tasks.length === 0 ? null
    : Math.round(tasks.reduce((sum, t) => sum + (runStatus[t.id] === "complete" ? 100 : (t.progress ?? 0)), 0) / tasks.length);
  const projectSources = !runsLoaded ? null
    : Object.values(sourceCounts).reduce((sum, c) => sum + c.papers + c.uploads, 0);

  return <div className="flex min-w-0 flex-1">
    <ProjectsPanel activeId={id} showWorkPackages activeSection="overview" />
    <div className="flex min-w-0 flex-1 flex-col">
      <TopBar current="Overview" trail={[{ label: "Projects", href: `${V2}/projects` }]} />
      <main className="flex flex-col gap-5 px-4 pt-8 pb-16 sm:px-6 lg:px-10">
        {loading ? <p className="text-sm text-[#667085]">Loading project…</p> : error ? <p role="alert" className="text-sm text-[#B42318]">Could not load project: {error}</p> : !project ? <p className="text-sm text-[#667085]">Project not found.</p> : <>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h1 className="text-2xl font-semibold tracking-[-0.02em] text-[#101D37] sm:text-3xl">{project.name}</h1>
              <p className="mt-1 text-sm text-[#667085]">{text("objective") || "Project overview."}</p>
            </div>
            <div className="flex flex-col items-end gap-1">
              <button type="button" onClick={download} className="rounded-[10px] border border-[#EDEDF0] bg-white px-4 py-2.5 text-sm font-semibold text-[#101D37]">Download Word document</button>
              {downloadError && <p role="alert" className="text-xs text-[#B42318]">{downloadError}</p>}
            </div>
          </div>

          <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <Stat value={tasks === null ? "—" : String(tasks.length)} label="Work Packages" />
            <Stat value={projectSources === null ? "—" : String(projectSources)} label="Sources" />
            <Stat value={projectProgress === null ? "—" : `${projectProgress}%`} label="Progress" />
            <Stat value={signalCount === null ? "—" : String(signalCount)} label="Signals" />
            <Stat value={String(gates.length)} label="Decision Gates" />
          </section>

          <ResearchFlowPanel projectId={id} question={text("objective")} refreshKey={finalDocKey} />

          <PipelinePanel projectId={id} workPackageCount={tasks === null ? null : tasks.length} onChanged={reloadAfterPipeline} />

          <FinalDocumentPanel projectId={id} refreshKey={finalDocKey} />

          <CapabilitiesPanel projectId={id} refreshKey={finalDocKey} />

          <section className="rounded-[20px] border border-[#EDEDF0] bg-white p-5">
            <h2 className="text-lg font-semibold text-[#101D37]">Upcoming</h2>
            {gates.length === 0 ? <p className="mt-4 text-sm text-[#667085]">No decision gates yet.</p> : <ul className="mt-4 flex flex-col gap-3">
              {gates.map((gate) => <li key={gate.id} className="rounded-[14px] border border-[#EDEDF0] p-4">
                <p className="font-semibold text-[#101D37]">{gate.gate_name}</p>
                <p className="mt-0.5 text-sm text-[#667085]">{project.name}{gate.acceptance_criteria ? ` · ${gate.acceptance_criteria}` : ""}</p>
                <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                  <span className="rounded-md border border-[#EDEDF0] px-2 py-1 text-[#344054]">{dateLabel(gate.target_date ?? "")}</span>
                  <span className="rounded-md border border-[#EDEDF0] px-2 py-1 text-[#344054]">Owner: {gate.decision_owner || "Not assigned"}</span>
                  <span className="rounded-md border border-[#EDEDF0] px-2 py-1 text-[#344054]">Approver: {gate.approver || "Not assigned"}</span>
                  <span className={`rounded-md px-2 py-1 font-medium ${priority.cls}`}>{priority.text}</span>
                  <label className="ml-auto flex items-center gap-2 text-[#344054]">Status
                    <select value={gate.status} onChange={(e) => void changeGate(gate.id, e.target.value as GateStatus)}
                      className="rounded-md border border-[#EDEDF0] bg-white px-2 py-1 text-xs text-[#101D37]">
                      {GATE_STATUSES.map((s) => <option key={s} value={s}>{s}</option>)}
                    </select>
                  </label>
                </div>
              </li>)}
            </ul>}
            {gateError && <p role="alert" className="mt-3 text-sm text-[#B42318]">{gateError}</p>}
          </section>

          <section className="rounded-[20px] border border-[#EDEDF0] bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-lg font-semibold text-[#101D37]">Work Packages</h2>
              <div className="flex flex-wrap items-center gap-2">
                <button type="button" onClick={() => void suggest()} disabled={suggesting}
                  className="rounded-[10px] border border-[#EDEDF0] bg-white px-4 py-2 text-sm font-semibold text-[#101D37] disabled:opacity-60">
                  {suggesting ? "Suggesting…" : "Suggest with AI"}
                </button>
                <NewWorkPackage projectId={id} onCreated={reloadTasks} />
              </div>
            </div>
            {suggestions !== null && <div className="mt-4 rounded-[14px] border border-[#EDEDF0] bg-[#FAFAFA] p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-[#101D37]">Suggested work packages</h3>
                {suggestions.length > 0 && <button type="button" onClick={() => void addAllSuggestions()} disabled={addingAll}
                  className="rounded-[10px] border border-[#EDEDF0] bg-white px-3 py-1.5 text-xs font-semibold text-[#101D37] disabled:opacity-60">
                  {addingAll ? "Adding…" : "Add all"}
                </button>}
              </div>
              {suggestions.length === 0
                ? <p className="mt-2 text-sm text-[#667085]">{suggestReply || "No work packages were suggested."}</p>
                : <ul className="mt-3 flex flex-col gap-3">
                  {suggestions.map((s, i) => <li key={`${s.title}-${i}`} className="rounded-[10px] border border-[#EDEDF0] bg-white p-3">
                    <p className="text-sm font-semibold text-[#101D37]">{s.title}</p>
                    {s.brief && <p className="mt-1 text-sm text-[#667085]">{s.brief}</p>}
                    <div className="mt-2 flex justify-end">
                      <button type="button" onClick={() => void addSuggestion(i)} disabled={adding[i]}
                        className="rounded-[10px] bg-blue px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-60">
                        {adding[i] ? "Adding…" : `Add ${s.title}`}
                      </button>
                    </div>
                  </li>)}
                </ul>}
            </div>}
            {suggestError && <p role="alert" className="mt-3 text-sm text-[#B42318]">{suggestError}</p>}
            {tasksError ? <p role="alert" className="mt-4 text-sm text-[#B42318]">Could not load work packages: {tasksError}</p> : tasks === null ? <p className="mt-4 text-sm text-[#667085]">Loading work packages…</p> : packages.length === 0 ? <p className="mt-4 text-sm text-[#667085]">No work packages yet.</p> : <table className="mt-4 w-full text-left text-sm">
              <thead><tr className="border-b border-[#EDEDF0] text-xs text-[#667085]"><th className="py-2 font-medium">Work Package</th><th className="py-2 font-medium">Responsible</th><th className="py-2 font-medium">Status</th><th className="py-2 font-medium">Sources</th><th className="py-2 font-medium">Research</th></tr></thead>
              <tbody>{packages.map((wp) => <tr key={wp.id} className="border-b border-[#EDEDF0] last:border-0">
                <td className="py-3"><Link href={`${V2}/projects/${id}/work-packages/${wp.id}`} className="font-medium text-[#101D37] hover:text-blue">{wp.title}</Link>{wp.output && <p className="mt-0.5 text-xs text-[#667085]">{project.name} · {wp.output}</p>}</td>
                <td className="py-3"><p className="text-[#344054]">{wp.owner}</p>{wp.department && <p className="mt-0.5 text-xs text-[#667085]">{wp.department}</p>}</td>
                <td className="py-3"><span className={`rounded-md px-2 py-1 text-xs font-medium ${STATUS_CLS[displayStatus(wp)] ?? "bg-[#F2F4F7] text-[#475467]"}`}>{displayStatus(wp)}</span></td>
                <td className="py-3 text-xs text-[#344054]">{sourceCounts[wp.id] ? `${sourceCounts[wp.id].papers} papers · ${sourceCounts[wp.id].uploads} uploads` : "—"}</td>
                <td className="py-3">
                  <span className="flex flex-wrap gap-2">
                    <button type="button" onClick={() => void openChat(wp.id)} disabled={opening[wp.id]}
                      className="rounded-[10px] border border-[#EDEDF0] bg-white px-3 py-1.5 text-xs font-semibold text-[#101D37] disabled:opacity-60">{opening[wp.id] ? "Opening…" : "Chat"}</button>
                    <button type="button" onClick={() => void startResearch(wp.id)}
                      disabled={!runsLoaded || starting[wp.id] || runStatus[wp.id] === "queued" || runStatus[wp.id] === "running"}
                      className="rounded-[10px] bg-blue px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-60">{!runsLoaded ? "Loading…" : starting[wp.id] ? "Starting…" : researchLabel(runStatus[wp.id])}</button>
                  </span>
                </td>
              </tr>)}</tbody>
            </table>}{researchError && <p role="alert" className="mt-3 text-sm text-[#B42318]">{researchError}</p>}
          </section>

          <AttachmentGallery projectId={id} />
          <section className="rounded-[20px] border border-[#EDEDF0] bg-white p-5"><h2 className="text-lg font-semibold text-[#101D37]">Project charter</h2><dl className="mt-4 grid gap-4 sm:grid-cols-2">
            {[ ["Project type", text("type")], ["Sponsor", text("sponsor")], ["Governance", text("governance")], ["Target completion", text("target")], ["Departments", departments.join(", ")], ["Deliverable", text("deliverable")], ["In scope", text("in_scope")], ["Out of scope", text("out_scope")] ].filter(([, value]) => value).map(([label, value]) => <div key={label}><dt className="text-xs font-medium text-[#667085]">{label}</dt><dd className="mt-1 whitespace-pre-line text-sm text-[#344054]">{value}</dd></div>)}
          </dl></section>
          {insights && <AssessmentCard insights={insights} />}
        </>}
        <RefinementBar projectId={id} onApplied={reloadTasks} />
      </main>
    </div>
  </div>;
}
