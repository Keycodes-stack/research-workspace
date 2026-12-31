"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type {
  DecisionReport, DecisionVersion, FinalDocument as FinalDocumentData, FinalDocumentMessage,
} from "@/lib/types";
import dynamic from "next/dynamic";

/* The same Syncfusion Word editor as the work package Workspace. */
const FinalDocEditor = dynamic(() => import("@/components/v2/projects/FinalDocEditor"), {
  ssr: false,
  loading: () => <p className="text-sm text-[#667085]">Opening the document editor…</p>,
});

/** Stored document as Markdown text for the editor: the raw stored text when
 *  present, otherwise the labelled sections assembled in order. */
function documentText(report: DecisionReport, fd: FinalDocumentData | string | null): string {
  if (typeof report.final_document === "string" && report.final_document.trim())
    return report.final_document;
  if (typeof fd === "string" && fd.trim()) return fd;
  const doc = fd && typeof fd === "object" ? fd : null;
  const parts: string[] = ["# Final research report", ""];
  const add = (title: string, body?: string | null) => {
    if (body && body.trim()) parts.push(`## ${title}`, "", body.trim(), "");
  };
  add("Research report", doc?.research_report || doc?.feasibility);
  add("Material comparison", doc?.material_comparison || doc?.comparison);
  add("Manufacturing", doc?.manufacturing);
  add("Financial", doc?.financial);
  for (const sec of doc?.sections ?? []) add(sec.title || sec.heading || "Section", sec.body || sec.text);
  add("Risk register", typeof doc?.risk_register === "string" ? doc.risk_register : null);
  add("Decision", doc?.decision);
  add("Monitoring", doc?.monitoring);
  add("Limitations", doc?.limitations);
  add("Evidence index", doc?.evidence_index);
  if (parts.length <= 2 && report.summary) parts.push(report.summary);
  return parts.join("\n");
}

const REC_LABEL: Record<string, string> = {
  go: "Go", conditional_go: "Conditional Go", no_go: "No-Go",
};
const calmNote = "rounded-[10px] border border-[#EDEDF0] bg-[#FAFAFA] px-3 py-2 text-sm text-[#344054]";
const card = "w-full rounded-[20px] border border-[#EDEDF0] bg-white p-5";

const when = (iso: string) => new Date(iso).toLocaleString("en-GB", {
  day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
});

/**
 * The final document workspace: the whole document in one place, its versions
 * (old approved documents stay listed and openable), and a chat thread about the
 * document. Answers come from the document and its evidence, with citations.
 */
export default function FinalDocumentWorkspace({ id }: { id: string }) {
  const [versions, setVersions] = useState<DecisionVersion[]>([]);
  const [report, setReport] = useState<DecisionReport | null>(null);
  const [finalDocument, setFinalDocument] = useState<FinalDocumentData | string | null>(null);
  const [messages, setMessages] = useState<FinalDocumentMessage[]>([]);
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [approving, setApproving] = useState(false);
  const [chips, setChips] = useState<string[]>([
    "What are the main risks and limitations in this document?",
    "What evidence would change this recommendation?",
  ]);
  const [error, setError] = useState("");
  const [threadOpen, setThreadOpen] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const threadEnd = useRef<HTMLDivElement>(null);

  const openVersion = useCallback(async (rid?: string) => {
    const d = rid ? await api.decisionVersion(id, rid) : await api.decision(id);
    setReport(d.report);
    setFinalDocument(d.final_document ?? d.report?.final_document ?? null);
  }, [id]);

  useEffect(() => {
    (async () => {
      try {
        const [v, chat] = await Promise.all([
          api.decisionVersions(id).catch(() => ({ versions: [] as DecisionVersion[] })),
          api.finalDocumentChat(id).catch(() => ({ messages: [] as FinalDocumentMessage[] })),
        ]);
        setVersions(v.versions);
        setMessages(chat.messages);
        await openVersion();
      } catch {
        setError("The final document could not load just now. Please try again.");
      } finally {
        setLoaded(true);
      }
    })();
  }, [id, openVersion]);

  useEffect(() => {
    threadEnd.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [messages.length]);

  const ask = async (text: string) => {
    const q = text.trim();
    if (!q || asking) return;
    setError("");
    setAsking(true);
    setQuestion("");
    try {
      const d = await api.finalDocumentAsk(id, q, report?.id);
      setMessages((m) => [...m, ...d.messages]);
      if (d.suggestions?.length) setChips(d.suggestions.slice(0, 2));
    } catch {
      setError("The models could not answer just now. Please try again.");
      setQuestion(q);
    } finally {
      setAsking(false);
    }
  };

  const approve = async () => {
    if (!report) return;
    setApproving(true);
    try {
      const d = await api.decisionApprove(id, report.id);
      setReport(d.report);
      setVersions((vs) => vs.map((v) => v.id === d.report.id
        ? { ...v, status: d.report.status, approved_at: d.report.approved_at } : v));
    } catch {
      setError("The final document could not be approved just now.");
    } finally {
      setApproving(false);
    }
  };

  if (!loaded) return <p className="text-sm text-[#667085]">Loading the final document…</p>;
  if (!report) return <section className={card}>
    <h2 className="text-lg font-semibold text-[#101D37]">No final document yet</h2>
    <p className="mt-1 text-sm text-[#667085]">
      Run the full research on the project page first. The final document and its
      chat thread will appear here.
    </p>
    {error && <p className={`${calmNote} mt-3`}>{error}</p>}
  </section>;

  return <div className={`grid w-full items-start gap-5 ${threadOpen ? "lg:grid-cols-[minmax(0,1fr)_380px]" : ""}`}>
    {/* Left: the document itself, as a white Word-style page. */}
    <div className="flex min-w-0 flex-col gap-4">
      {versions.length > 1 && <section className="rounded-[14px] border border-[#EDEDF0] bg-white px-4 py-3 print:hidden">
        <div className="flex flex-nowrap items-center gap-2 overflow-x-auto pb-0.5">
          <span className="text-xs font-semibold text-[#101D37]">Versions</span>
          {versions.map((v) => <button key={v.id} type="button" onClick={() => void openVersion(v.id)}
            className={`shrink-0 whitespace-nowrap rounded-md border px-2 py-1 text-xs font-medium ${
              v.id === report.id
                ? "border-blue bg-[#EEF3FE] text-[#101D37]"
                : "border-[#EDEDF0] bg-white text-[#475467]"}`}>
            {REC_LABEL[v.recommendation] ?? v.recommendation} · {v.status === "approved" ? "Approved" : "Draft"} · {when(v.created_at)}
          </button>)}
        </div>
      </section>}

      <div className="flex flex-wrap items-center gap-3 print:hidden">
        <p className="text-sm text-[#667085]">
          {when(report.created_at)} · {report.status === "approved"
            ? "Approved" : "Draft — needs human approval"}
        </p>
        <span className={`rounded-md px-2.5 py-1 text-sm font-semibold ${
          report.recommendation === "go" ? "bg-[#ECFDF3] text-[#067647]"
          : report.recommendation === "conditional_go" ? "bg-[#FFFAEB] text-[#B54708]"
          : "bg-[#F2F4F7] text-[#475467]"}`}>
          {REC_LABEL[report.recommendation] ?? report.recommendation}
        </span>
        <span className="flex-1" />
        {!threadOpen && <button type="button" onClick={() => setThreadOpen(true)}
          className="rounded-[10px] border border-[#EDEDF0] bg-white px-4 py-2 text-sm font-semibold text-[#101D37]">
          Ask
        </button>}
        {report.status === "draft" && <button type="button" disabled={approving}
          onClick={() => void approve()}
          className="rounded-[10px] bg-blue px-4 py-2 text-sm font-semibold text-white disabled:opacity-60">
          {approving ? "Approving…" : "Approve final document"}
        </button>}
      </div>

      {/* The document in the same Word editor as the work package Workspace. */}
      <FinalDocEditor key={report.id} projectId={id} report={report} threadOpen={threadOpen}
        documentText={documentText(report, finalDocument)}
        onSaved={(saved, createdNew) => {
          if (createdNew) {
            setReport(saved);
            setVersions((vs) => [{
              id: saved.id, recommendation: saved.recommendation, status: saved.status,
              approved_at: saved.approved_at, created_at: saved.created_at,
              has_document: true, findings: saved.evidence_ids.length,
            }, ...vs]);
          } else {
            setReport((r) => (r && r.id === saved.id ? { ...r, ...saved } : r));
          }
        }} />
    </div>

    {/* Right: the thread, beside the document. Below it on small screens. */}
    {threadOpen && <section className="flex max-h-[calc(100vh-140px)] flex-col rounded-[20px] border border-[#EDEDF0] bg-white p-5 lg:sticky lg:top-5 print:hidden">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-base font-semibold text-[#101D37]">Ask about this document</h2>
        <button type="button" aria-label="Close chat" title="Close chat"
          onClick={() => setThreadOpen(false)}
          className="flex size-8 shrink-0 items-center justify-center rounded-md text-lg leading-none text-[#475467] hover:bg-[#F2F4F7]">
          ×
        </button>
      </div>
      <div className="mt-4 flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pr-1">
        {messages.length === 0 && <p className="text-sm text-[#667085]">
          No questions yet. Ask the first one below.
        </p>}
        {messages.map((m) => <div key={m.id}
          className={m.role === "user"
            ? "self-end rounded-[14px] bg-[#EEF3FE] px-3.5 py-2.5 text-sm text-[#101D37] max-w-[92%]"
            : "self-start rounded-[14px] border border-[#EDEDF0] bg-[#FAFAFA] px-3.5 py-2.5 text-sm leading-[1.6] text-[#344054] max-w-[96%]"}>
          <p className="whitespace-pre-line">{m.content}</p>
          {m.citations?.length > 0 && <ul className="mt-2 flex flex-col gap-1 border-t border-[#EDEDF0] pt-2">
            {m.citations.map((c) => <li key={c.seq} className="text-xs text-[#667085]">
              <a href={`/projects/${id}/evidence`} className="font-medium text-blue underline underline-offset-2">{c.label}</a>
              {c.source_title ? <> · {c.source_title}</> : null}
              {c.doi ? <> · <a href={`https://doi.org/${c.doi}`} target="_blank" rel="noreferrer"
                className="text-blue underline underline-offset-2">DOI {c.doi}</a></> : null}
            </li>)}
          </ul>}
        </div>)}
        {asking && <p className="text-sm text-[#667085]">Checking the document…</p>}
        <div ref={threadEnd} />
      </div>

      {chips.length > 0 && <div className="mt-4 flex flex-wrap items-center gap-2">
        <span className="text-xs text-[#667085]">Next, you could ask:</span>
        {chips.map((c) => <button key={c} type="button" disabled={asking}
          onClick={() => void ask(c)}
          className="rounded-md border border-[#EDEDF0] bg-white px-2.5 py-1.5 text-left text-xs font-medium text-[#344054] disabled:opacity-60">
          {c}
        </button>)}
      </div>}

      <div className="mt-4 flex gap-2">
        <input value={question} onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") void ask(question); }}
          placeholder="Ask about this document…"
          className="min-w-0 flex-1 rounded-[10px] border border-[#EDEDF0] px-3 py-2.5 text-sm text-[#101D37] outline-none" />
        <button type="button" disabled={asking || !question.trim()}
          onClick={() => void ask(question)}
          className="rounded-[10px] bg-blue px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-60">
          {asking ? "Asking…" : "Ask"}
        </button>
      </div>
      {error && <p className={`${calmNote} mt-3`}>{error}</p>}
    </section>}
  </div>;
}
