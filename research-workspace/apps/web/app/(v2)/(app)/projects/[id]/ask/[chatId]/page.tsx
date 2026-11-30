"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import TopBar from "@/components/v2/dashboard/TopBar";
import ProjectsPanel from "@/components/v2/dashboard/ProjectsPanel";
import AskComposer from "@/components/v2/ask/AskComposer";
import AnswerCard from "@/components/v2/ask/AnswerCard";
import AnswerError from "@/components/v2/ask/AnswerError";
import { useProjects } from "@/components/v2/V2Frame";
import { api } from "@/lib/api";
import type { AskResult, EvidenceItem, EvidenceRun, EvidenceScope, Message } from "@/lib/types";
import { plainContent } from "@/lib/v2/answer";
import { pending, prefs, runAsk } from "@/lib/v2/ask";
import { isRunActive, runBeforeAsk, runToAskResult } from "@/lib/v2/runTurn";
import { V2 } from "@/lib/v2/routes";

/*
 * One chat of a project (no design screen: styled after the design's Project Chats). History comes from the server,
 * so a chat looks the same in every browser. A question from Home arrives through `pending` and is asked on open.
 *
 * A thread always belongs to one work package task, and when that task has an evidence run the run is a turn in
 * this chat, in the same style as the other turns — never a separate panel. While the run is queued or running
 * the turn is the "Working on it…" steps block (live steps, polled every 4s); when it completes the turn is an
 * AnswerCard built from the run record, with the complete-research line and a View evidence link; when it fails
 * the turn is an AnswerError whose retry re-runs the research and stays in the chat. The turn is derived from
 * the server run record on every load, so leaving mid-run and coming back re-renders the same turn. A plain Ask
 * chat's task has no run, so no run turn appears there.
 */
type Turn =
  | { kind: "question"; id: string; text: string }
  | { kind: "answer"; id: string; result: AskResult }
  | { kind: "note"; id: string; text: string }          // an older answer saved without its details
  | { kind: "error"; id: string; text: string; question: string };

const toTurns = (messages: Message[]): Turn[] =>
  messages.map((m) =>
    m.role === "user" ? { kind: "question", id: m.id, text: m.content }
      : m.final ? { kind: "answer", id: m.id, result: m.final }
        : { kind: "note", id: m.id, text: plainContent(m.content) });

function Bubble({ children, mine }: { children: React.ReactNode; mine?: boolean }) {
  return (
    <div className={`max-w-[85%] rounded-xl border border-[#EDEDF0] px-2.5 py-2 text-sm leading-[1.5] tracking-[-0.02em] break-words text-[#101D37] sm:max-w-[70%] ${
      mine ? "self-end bg-[#FAFAFA]" : "self-start bg-white"}`}>
      {children}
    </div>
  );
}

export default function ChatPage() {
  const { id: projectId, chatId } = useParams<{ id: string; chatId: string }>();
  const { projects } = useProjects();
  const project = projects.find((p) => p.id === projectId);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [steps, setSteps] = useState<string[] | null>(null);       // live steps while a question is answered
  const [scope, setScope] = useState<EvidenceScope>("both");
  const [panel, setPanel] = useState<string | undefined>(undefined); // seeded from the project's stored settings
  const listRef = useRef<HTMLDivElement>(null);
  const started = useRef(false);

  // The linked work package's research run (null: no run — a plain Ask chat — or not loaded yet).
  const [runTaskId, setRunTaskId] = useState<string | null>(null);
  const [run, setRun] = useState<EvidenceRun | null>(null);
  const [runItems, setRunItems] = useState<EvidenceItem[]>([]);
  const [runSteps, setRunSteps] = useState<string[]>([]);          // live steps while the run is active
  const [threadTitle, setThreadTitle] = useState<string | null>(null);
  const [firstAskAt, setFirstAskAt] = useState<string | null>(null);
  const [runRetryError, setRunRetryError] = useState<string | null>(null);
  const runRef = useRef<EvidenceRun | null>(null);
  const runStatus = run?.status ?? null;
  useEffect(() => { runRef.current = run; });

  const ask = async (question: string, s: EvidenceScope) => {
    const key = `${Date.now()}`;
    setTurns((t) => [...t, { kind: "question", id: `q${key}`, text: question }]);
    setSteps([]);
    try {
      const result = await runAsk(chatId, question, s, setSteps);
      setTurns((t) => [...t, { kind: "answer", id: result.message_id ?? `a${key}`, result }]);
    } catch (e) {
      setTurns((t) => [...t, { kind: "error", id: `e${key}`, question, text: e instanceof Error ? e.message : "The question could not be answered." }]);
    } finally {
      setSteps(null);
    }
  };

  /** Re-run the research for the linked work package, and stay in the chat: the run turn goes back to its
   * live-steps block as soon as the server reports the run queued, and the poll below keeps it updated. */
  const retryRun = async () => {
    if (!runTaskId) return;
    setRunRetryError(null);
    try {
      await api.runTaskEvidence(runTaskId);
      setRunSteps([]);
      const ev = await api.taskEvidence(runTaskId);
      setRun(ev.run);
      setRunItems(ev.items);
    } catch (e) {
      setRunRetryError(e instanceof Error ? e.message : "The research could not be started again.");
    }
  };

  useEffect(() => {
    // Strict mode runs effects twice in development: load and ask once per chat.
    if (started.current) return;
    started.current = true;
    const first = pending.take(chatId);
    setScope(first?.scope ?? prefs.scope());
    prefs.setProject(projectId);
    // Seed the ask box from the project's stored research settings (fall back to the browser
    // preference when the project has none). A pending question's scope wins over the stored one.
    // Guarded: older api mocks (and the home-ask tests) have no `project` method.
    if (typeof api.project === "function") {
      api.project(projectId)
        .then((p) => {
          const rs = p.research_settings;
          if (!rs) return;
          if (!first && rs.evidence_scope) setScope(rs.evidence_scope);
          if (rs.panel) setPanel(rs.panel);
        })
        .catch(() => { /* stored settings are best-effort; the preference fallback already applies */ });
    }
    api.messages(chatId)
      .then((m) => {
        setTurns(toTurns(m));
        const times = m.map((x) => x.created_at).filter(Boolean).sort();
        if (times.length) setFirstAskAt(times[0]);
      })
      .catch((e) => setLoadError(e instanceof Error ? e.message : "Could not load this chat."))
      .finally(() => {
        setLoading(false);
        if (first) void ask(first.question, first.scope);
      });
    // The thread belongs to one work package task: load that task's run, and the thread's title (api.thread
    // returns ids only, so the title comes from the task's thread list). Guarded like api.project above:
    // older api mocks have no thread/task/taskEvidence, and a failed run lookup must never break the chat.
    if (typeof api.thread === "function") {
      api.thread(chatId)
        .then(async (t) => {
          setRunTaskId(t.task_id);
          if (typeof api.task === "function") {
            try {
              const detail = await api.task(t.task_id);
              const row = detail.threads?.find((th) => th.id === chatId);
              if (row?.title) setThreadTitle(row.title);
            } catch { /* the thread title is best-effort; the chat still loads */ }
          }
          if (typeof api.taskEvidence === "function") {
            try {
              const ev = await api.taskEvidence(t.task_id);
              setRun(ev.run);
              setRunItems(ev.items);
            } catch { /* no run turn; the chat still loads */ }
          }
        })
        .catch(() => { /* no run turn; the chat still loads */ });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chatId, projectId]);

  // While the linked run is active, poll its state (and live steps) every 4s, so the turn shows up and updates
  // live — including a run started just after this chat opened. Polling stops once the run reaches a final
  // state, and after 2 minutes when no run has appeared at all (a later start is picked up when the chat is
  // reopened, from the stored run record). A failed step poll keeps the last shown steps; the run poll still
  // reports status. Restarts when the run's status changes (a retry moves it back to queued).
  useEffect(() => {
    if (!runTaskId || typeof api.taskEvidence !== "function") return;
    let alive = true;
    let ticks = 0;
    let timer: ReturnType<typeof setInterval> | null = null;
    const stop = () => { if (timer) { clearInterval(timer); timer = null; } };
    const tick = async () => {
      if (!alive) return;
      ticks += 1;
      const current = runRef.current;
      if (current && !isRunActive(current)) { stop(); return; }
      if (!current && ticks > 30) { stop(); return; }
      try {
        const ev = await api.taskEvidence(runTaskId);
        if (!alive) return;
        setRun(ev.run);
        setRunItems(ev.items);
        if (ev.run && isRunActive(ev.run) && typeof api.taskProgress === "function") {
          try {
            const p = await api.taskProgress(runTaskId);
            if (alive) setRunSteps(p.steps ?? []);
          } catch { /* keep the last steps; the run poll still reports status */ }
        }
        if (ev.run && !isRunActive(ev.run)) stop();
      } catch { /* keep the last state; the next tick retries */ }
    };
    void tick();
    timer = setInterval(() => void tick(), 4000);
    return () => { alive = false; stop(); };
  }, [runTaskId, runStatus]);

  useEffect(() => {
    const el = listRef.current;
    el?.scrollTo?.({ top: el.scrollHeight, behavior: "smooth" });   // keep the newest message in view
  }, [turns.length, steps?.length, runStatus, runSteps.length]);

  const title = turns.find((t) => t.kind === "question")?.text ?? threadTitle ?? "New chat";
  const runFirst = run ? runBeforeAsk(run, firstAskAt) : true;

  // The run turn, derived from the server run record: while the run is active the steps block (the same one an
  // answer uses); once complete, the AnswerCard built from the run, with the complete-research line and a link
  // to the Evidence page filtered to this work package; on failure, the retryable error. A run that is waiting
  // for its sources is a plain note with the server's own words. No run (or not started): no turn at all.
  // When the in-memory steps are gone mid-run, the block says "Researching…" — never a faked step.
  const runTurn = run && run.status !== "not_started" ? (
    run.status === "queued" || run.status === "running" ? (
      <div key="run" className="self-start rounded-xl border border-[#EDEDF0] bg-[#FAFAFA] px-2.5 py-2" role="status">
        <p className="text-xs font-medium text-[#101D37]">Working on it…</p>
        <ol className="mt-1 flex flex-col gap-0.5 text-xs leading-[1.5] text-body">
          {(runSteps.length ? runSteps : ["Researching…"]).map((s, i) => <li key={i}>{s}</li>)}
        </ol>
      </div>
    ) : run.status === "complete" ? (
      <div key="run" className="flex w-full flex-col gap-1.5">
        <AnswerCard result={runToAskResult(run, runItems)} projectId={projectId} />
        <p className="text-sm text-body">
          {run.papers_read} papers read{run.statement ? ` · ${run.statement}` : ""}
        </p>
        <p>
          <Link href={`${V2}/projects/${projectId}/evidence?work_package=${run.task_id}`} className="text-sm font-medium text-blue">
            View evidence →
          </Link>
        </p>
      </div>
    ) : run.status === "failed" ? (
      <div key="run" className="flex w-full flex-col gap-2">
        <AnswerError message={run.error || "The research failed."} onRetry={() => void retryRun()} />
        {runRetryError && <p role="alert" className="text-sm text-[#B42318]">{runRetryError}</p>}
      </div>
    ) : (
      <Bubble key="run">{run.statement ?? "Waiting for sources."}</Bubble>
    )
  ) : null;

  return (
    <div className="flex min-w-0 flex-1">
      <ProjectsPanel activeId={projectId} />
      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar current="Chat" trail={[{ label: project?.name ?? "Project", href: `${V2}/projects/${projectId}` }]} />

        <main className="flex min-h-0 flex-1 flex-col gap-5 px-4 pt-10 pb-10 sm:px-6 lg:px-10">
          <h1 className="truncate text-xl leading-[1.2] font-semibold tracking-[-0.02em] text-[#101D37] sm:text-2xl" title={title}>
            {title}
          </h1>

          <section className="flex min-h-[420px] w-full flex-1 flex-col gap-5 rounded-2xl border border-[#EDEDF0] bg-white p-4">
            <div ref={listRef} aria-live="polite" className="chat-scroll flex max-h-[calc(100dvh-420px)] min-h-[200px] flex-1 flex-col gap-4 overflow-y-auto pr-2.5">
              {loading && <p className="text-sm text-body">Loading the chat…</p>}
              {loadError && <p role="alert" className="text-sm text-[#B42318]">Could not load this chat: {loadError}</p>}
              {!loading && !loadError && turns.length === 0 && steps == null && run == null && (
                <p className="text-sm text-body">Ask a question about this project below.</p>
              )}
              {runTurn && runFirst && runTurn}
              {turns.map((t) =>
                t.kind === "question" ? <Bubble key={t.id} mine>{t.text}</Bubble>
                  : t.kind === "answer" ? <AnswerCard key={t.id} result={t.result} projectId={projectId} />
                    : t.kind === "note" ? <Bubble key={t.id}>{t.text}</Bubble>
                      : <AnswerError key={t.id} message={t.text} onRetry={() => void ask(t.question, scope)} />)}
              {runTurn && !runFirst && runTurn}
              {steps != null && (
                <div className="self-start rounded-xl border border-[#EDEDF0] bg-[#FAFAFA] px-2.5 py-2" role="status">
                  <p className="text-xs font-medium text-[#101D37]">Working on it…</p>
                  <ol className="mt-1 flex flex-col gap-0.5 text-xs leading-[1.5] text-body">
                    {(steps.length ? steps : ["Starting…"]).map((s, i) => <li key={i}>{s}</li>)}
                  </ol>
                </div>
              )}
            </div>

            <AskComposer
              projectId={projectId}
              scope={scope}
              onScopeChange={(s) => { setScope(s); prefs.setScope(s); }}
              panel={panel}
              onPanelChange={setPanel}
              busy={steps != null || loading}
              onAsk={(q) => void ask(q, scope)}
              placeholder="Ask a follow-up question.."
            />
          </section>
        </main>
      </div>
    </div>
  );
}
