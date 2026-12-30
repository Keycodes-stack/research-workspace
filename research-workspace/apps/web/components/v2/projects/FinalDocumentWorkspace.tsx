"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type {
  DecisionReport, DecisionVersion, FinalDocument as FinalDocumentData, FinalDocumentMessage,
} from "@/lib/types";
import { FinalDocumentView } from "@/components/v2/projects/FinalDocument";

const REC_LABEL: Record<string, string> = {
  go: "Go", conditional_go: "Conditional Go", no_go: "No-Go",
};
const chip = "rounded-md bg-[#F2F4F7] px-2 py-1 text-xs font-medium text-[#475467]";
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
  const [note, setNote] = useState("");
  const [messages, setMessages] = useState<FinalDocumentMessage[]>([]);
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [approving, setApproving] = useState(false);
  const [chips, setChips] = useState<string[]>([
    "What are the main risks and limitations in this document?",
    "What evidence would change this recommendation?",
  ]);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const threadEnd = useRef<HTMLDivElement>(null);

  const openVersion = useCallback(async (rid?: string) => {
    const d = rid ? await api.decisionVersion(id, rid) : await api.decision(id);
    setReport(d.report);
    setFinalDocument(d.final_document ?? d.report?.final_document ?? null);
    setNote(d.limitations_note ?? "");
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

  return <div className="flex w-full flex-col gap-5">
    {versions.length > 1 && <section className={card}>
      <h2 className="text-lg font-semibold text-[#101D37]">Document versions</h2>
      <p className="mt-1 text-sm text-[#667085]">
        New research creates a new draft. Approved versions stay here and can be reopened.
      </p>
      <ul className="mt-3 flex flex-col">
        {versions.map((v) => <li key={v.id}>
          <button type="button" onClick={() => void openVersion(v.id)}
            className={`flex w-full flex-wrap items-center gap-2 border-b border-[#EDEDF0] px-1 py-2.5 text-left text-sm last:border-0 ${
              v.id === report.id ? "font-semibold text-[#101D37]" : "text-[#344054]"}`}>
            <span>{REC_LABEL[v.recommendation] ?? v.recommendation}</span>
            <span className={chip}>{v.status === "approved" ? "Approved" : "Draft"}</span>
            <span className="text-[#667085]">{when(v.created_at)}</span>
            <span className="text-[#667085]">{v.findings} findings</span>
            {v.id === report.id && <span className={chip}>Open</span>}
          </button>
        </li>)}
      </ul>
    </section>}

    <section className={card}>
      <h2 className="text-lg font-semibold text-[#101D37]">Final judge document</h2>
      <p className="mt-1 text-sm text-[#667085]">
        {when(report.created_at)} · {report.status === "approved"
          ? "Approved" : "Draft — needs human approval"}
      </p>
      <div className="mt-4">
        <FinalDocumentView projectId={id} report={report} finalDocument={finalDocument}
          limitationsNote={note} onApprove={() => void approve()} approving={approving} />
      </div>
    </section>

    <section className={card}>
      <h2 className="text-lg font-semibold text-[#101D37]">Ask about this document</h2>
      <p className="mt-1 text-sm text-[#667085]">
        Answers come from this document and its evidence, with citations. If the
        evidence does not answer, it will say so.
      </p>
      <div className="mt-4 flex flex-col gap-3">
        {messages.length === 0 && <p className="text-sm text-[#667085]">
          No questions yet. Ask the first one below.
        </p>}
        {messages.map((m) => <div key={m.id}
          className={m.role === "user"
            ? "self-end rounded-[14px] bg-[#EEF3FE] px-4 py-3 text-sm text-[#101D37] max-w-[85%]"
            : "self-start rounded-[14px] border border-[#EDEDF0] bg-[#FAFAFA] px-4 py-3 text-sm leading-[1.6] text-[#344054] max-w-[92%]"}>
          <p className="whitespace-pre-line">{m.content}</p>
          {m.citations?.length > 0 && <ul className="mt-2 flex flex-col gap-1 border-t border-[#EDEDF0] pt-2">
            {m.citations.map((c) => <li key={c.seq} className="text-xs text-[#667085]">
              <span className="font-medium text-[#344054]">{c.label}</span>
              {c.source_title ? <> · {c.source_title}</> : null}
              {c.doi ? <> · DOI {c.doi}</> : null}
            </li>)}
          </ul>}
        </div>)}
        {asking && <p className="text-sm text-[#667085]">Model A is checking the document…</p>}
        <div ref={threadEnd} />
      </div>

      {chips.length > 0 && <div className="mt-4 flex flex-wrap items-center gap-2">
        <span className="text-xs text-[#667085]">Next, you could ask:</span>
        {chips.map((c) => <button key={c} type="button" disabled={asking}
          onClick={() => void ask(c)}
          className="rounded-md border border-[#EDEDF0] bg-white px-2.5 py-1.5 text-xs font-medium text-[#344054] disabled:opacity-60">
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
    </section>
  </div>;
}
