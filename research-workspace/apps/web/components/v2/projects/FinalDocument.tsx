"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { DecisionReport, FinalDocument as FinalDocumentData } from "@/lib/types";
import { V2 } from "@/lib/v2/routes";
import { ModelComparisonTable } from "@/components/v2/projects/ResearchFlow";

const REC_LABEL: Record<string, string> = {
  go: "Go", conditional_go: "Conditional Go", no_go: "No-Go",
};
const REC_CLS: Record<string, string> = {
  go: "bg-[#ECFDF3] text-[#067647]",
  conditional_go: "bg-[#FFFAEB] text-[#B54708]",
  no_go: "bg-[#F2F4F7] text-[#475467]",
};
const chip = "rounded-md bg-[#F2F4F7] px-2 py-1 text-xs font-medium text-[#475467]";
const calmNote = "rounded-[10px] border border-[#EDEDF0] bg-[#FAFAFA] px-3 py-2 text-sm text-[#344054]";

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return <div className="mt-4">
    <h3 className="text-sm font-semibold text-[#101D37]">{title}</h3>
    <div className="mt-1.5 text-sm leading-[1.6] text-[#344054]">{children}</div>
  </div>;
}

const paragraphs = (text: string) =>
  text.split(/\n{2,}/).map((p, i) => <p key={i} className={i > 0 ? "mt-2 whitespace-pre-line" : "whitespace-pre-line"}>{p}</p>);

/** Inline **bold** and bare URLs as React nodes — no HTML injection, ever. */
function inline(text: string): React.ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|https?:\/\/[^\s)]+)/g).filter(Boolean).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) {
      return <strong key={i} className="text-[#101D37]">{part.slice(2, -2)}</strong>;
    }
    if (/^https?:\/\//.test(part)) {
      return <a key={i} href={part} target="_blank" rel="noreferrer"
        className="break-all font-medium text-blue no-underline">{part}</a>;
    }
    return <span key={i}>{part}</span>;
  });
}

/**
 * The final document as the server writes it: markdown with # headings, ## sections
 * (Research report, Material comparison, Manufacturing, Financial, Risk register,
 * Decision, Monitoring, Limitations, Evidence index), ### work packages, - bullets,
 * numbered lists and | comparison tables |. Rendered as real headings, lists and
 * tables in the old design language, not raw markdown.
 */
const tableCells = (line: string) =>
  line.replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
const isTableRow = (line: string) => line.startsWith("|") && line.endsWith("|") && line.includes("|", 1);
const isTableSeparator = (line: string) => isTableRow(line) && /^[|:\-\s]+$/.test(line);

function MarkdownDocument({ text }: { text: string }) {
  const blocks: React.ReactNode[] = [];
  let bullets: string[] = [];
  let numbered: string[] = [];
  let table: string[][] = [];
  const flushBullets = () => {
    if (bullets.length === 0) return;
    const items = bullets;
    bullets = [];
    blocks.push(<ul key={`ul-${blocks.length}`} className="mt-2 flex list-disc flex-col gap-1.5 pl-5">
      {items.map((b, i) => <li key={i}>{inline(b)}</li>)}
    </ul>);
  };
  const flushNumbered = () => {
    if (numbered.length === 0) return;
    const items = numbered;
    numbered = [];
    blocks.push(<ol key={`ol-${blocks.length}`} className="mt-2 flex list-decimal flex-col gap-1.5 pl-5">
      {items.map((b, i) => <li key={i}>{inline(b)}</li>)}
    </ol>);
  };
  const flushTable = () => {
    if (table.length === 0) return;
    const rows = table;
    table = [];
    const [head, ...body] = rows;
    blocks.push(
      <div key={`table-${blocks.length}`} className="mt-3 overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead>
            <tr className="border-b border-[#EDEDF0] text-xs text-[#667085]">
              {head.map((c, i) => <th key={i} className="px-2 py-2 font-medium first:pl-0">{inline(c)}</th>)}
            </tr>
          </thead>
          <tbody>
            {body.map((row, i) => (
              <tr key={i} className="border-b border-[#EDEDF0] last:border-0">
                {row.map((c, j) => (
                  <td key={j} className={`px-2 py-2.5 align-top first:pl-0 ${j === 0 ? "font-medium text-[#101D37]" : "text-[#344054]"}`}>
                    {inline(c)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>,
    );
  };
  const flushAll = () => { flushBullets(); flushNumbered(); flushTable(); };
  for (const rawLine of text.split("\n")) {
    const line = rawLine.trim();
    if (!line) { flushAll(); continue; }
    if (isTableSeparator(line)) continue;
    if (isTableRow(line)) { flushBullets(); flushNumbered(); table.push(tableCells(line)); continue; }
    flushTable();
    const heading = /^(#{1,4})\s+(.*)$/.exec(line);
    if (heading) {
      flushBullets(); flushNumbered();
      const level = heading[1].length;
      blocks.push(level === 1
        ? <h3 key={blocks.length} className="mt-1 text-base font-semibold text-[#101D37]">{inline(heading[2])}</h3>
        : level === 2
          ? <h3 key={blocks.length} className="mt-5 text-sm font-semibold text-[#101D37]">{inline(heading[2])}</h3>
          : <h4 key={blocks.length} className="mt-3 text-sm font-medium text-[#101D37]">{inline(heading[2])}</h4>);
      continue;
    }
    if (line.startsWith("- ") || line.startsWith("* ")) { flushNumbered(); bullets.push(line.slice(2)); continue; }
    const numberedLine = /^\d+[.)]\s+(.*)$/.exec(line);
    if (numberedLine) { flushBullets(); numbered.push(numberedLine[1]); continue; }
    flushBullets(); flushNumbered();
    blocks.push(<p key={blocks.length} className="mt-2">{inline(line)}</p>);
  }
  flushAll();
  return <div className="text-sm leading-[1.6] text-[#344054]">{blocks}</div>;
}

/**
 * The final judge document: feasibility, comparison, risks, the Go / Conditional / No-Go
 * recommendation, evidence links and limitations. Renders the sections the server sent;
 * when no final_document arrived yet it falls back to the decision report's summary and
 * risks — the same facts, never invented sections. A draft carries a Draft badge and an
 * Approve button (the existing decision approve endpoint) until a human approves it.
 */
export function FinalDocumentView({ projectId, report, finalDocument, limitationsNote, onApprove, approving }: {
  projectId: string;
  report: DecisionReport;
  finalDocument?: FinalDocumentData | string | null;
  limitationsNote?: string;
  onApprove?: () => void;
  approving?: boolean;
}) {
  const doc: FinalDocumentData | null = finalDocument && typeof finalDocument === "object" ? finalDocument : null;
  const docText = typeof finalDocument === "string" && finalDocument.trim() ? finalDocument : null;
  const recommendation = doc?.recommendation && REC_LABEL[doc.recommendation] ? doc.recommendation : report.recommendation;
  const riskRows = Array.isArray(doc?.risk_register) && doc.risk_register.length > 0
    ? doc.risk_register
    : Array.isArray(doc?.risks) && doc.risks.length > 0 ? doc.risks : null;
  const risks = riskRows
    ? riskRows.map((r) => (typeof r === "string" ? { risk: r, detail: "", severity: "" } : r))
    : report.risks;
  const evidenceLinks = Array.isArray(doc?.evidence_links) ? doc.evidence_links : [];
  // The stored document already carries the panel-of-models table (with its Action
  // column) inside its Decision/Monitoring section; rendering doc.model_comparison
  // again above it showed the same rows twice. Only fall back to the rows table when
  // the document itself has no panel section (older documents).
  const docHasPanel = [docText, doc?.decision, doc?.monitoring,
    ...(doc?.sections ?? []).map((s) => s.body || s.text)]
    .some((t) => typeof t === "string" && /panel of models/i.test(t));

  return <div>
    <div className="flex flex-wrap items-center gap-2">
      <span className={`rounded-md px-2.5 py-1 text-sm font-semibold ${REC_CLS[recommendation] ?? chip}`}>
        {REC_LABEL[recommendation] ?? recommendation}
      </span>
      <span className={chip}>{report.status === "approved" ? "Approved" : "Draft — needs human approval"}</span>
      {doc?.title && <span className="text-sm font-medium text-[#101D37]">{doc.title}</span>}
      <span className="flex-1" />
      {report.status === "draft" && onApprove && <button type="button" onClick={onApprove} disabled={approving}
        className="rounded-[10px] bg-blue px-4 py-2 text-sm font-semibold text-white disabled:opacity-60">
        {approving ? "Approving…" : "Approve final document"}
      </button>}
    </div>

    {!docHasPanel && doc?.model_comparison && doc.model_comparison.length > 0 && (
      <ModelComparisonTable rows={doc.model_comparison} />
    )}
    {docText && <div className="mt-4"><MarkdownDocument text={docText} /></div>}
    {!docText && <>
      {/* Deliverable-labelled sections, in deliverable order. Older documents carry
          feasibility/comparison instead of research_report/material_comparison, and a
          document with neither falls back to the decision report summary — the same
          facts, never invented sections. Section bodies render as markdown so a
          comparison table inside one shows as a table. */}
      {(doc?.research_report || doc?.feasibility)
        ? <Section title="Research report"><MarkdownDocument text={doc?.research_report || doc?.feasibility || ""} /></Section>
        : !doc && <Section title="Research report">{paragraphs(report.summary)}</Section>}
      {(doc?.material_comparison || doc?.comparison) && (
        <Section title="Material comparison">
          <MarkdownDocument text={doc?.material_comparison || doc?.comparison || ""} />
        </Section>
      )}
      {doc?.manufacturing && (
        <Section title="Manufacturing"><MarkdownDocument text={doc.manufacturing} /></Section>
      )}
      {doc?.financial && (
        <Section title="Financial"><MarkdownDocument text={doc.financial} /></Section>
      )}
      {(doc?.sections ?? []).map((s, i) => {
        const title = s.title || s.heading;
        const body = s.body || s.text;
        if (!body) return null;
        return <Section key={i} title={title || `Section ${i + 1}`}><MarkdownDocument text={body} /></Section>;
      })}
      {typeof doc?.risk_register === "string" && doc.risk_register.trim()
        ? <Section title="Risk register"><MarkdownDocument text={doc.risk_register} /></Section>
        : typeof doc?.risks === "string" && doc.risks.trim()
          ? <Section title="Risk register"><MarkdownDocument text={doc.risks} /></Section>
          : risks.length > 0 && <Section title="Risk register">
            <ul className="flex flex-col gap-2">
              {risks.map((r, i) => <li key={i}>
                {r.severity && <span className={`${chip} mr-2`}>{r.severity}</span>}
                <strong className="text-[#101D37]">{r.risk}</strong>
                {r.detail ? <>: {r.detail}</> : null}
              </li>)}
            </ul>
          </Section>}
      {doc?.decision && (
        <Section title="Decision"><MarkdownDocument text={doc.decision} /></Section>
      )}
      {doc?.monitoring && (
        <Section title="Monitoring"><MarkdownDocument text={doc.monitoring} /></Section>
      )}
      {(doc?.limitations || limitationsNote) && <Section title="Limitations">
        <MarkdownDocument text={doc?.limitations || limitationsNote || ""} />
      </Section>}
      <Section title="Evidence index">
        {doc?.evidence_index
          ? <MarkdownDocument text={doc.evidence_index} />
          : evidenceLinks.length > 0
            ? <ul className="flex flex-col gap-1.5">
              {evidenceLinks.map((link, i) => {
                const label = typeof link === "string" ? link : link.label || link.title || link.url || `Evidence ${i + 1}`;
                const url = typeof link === "string" ? null : link.url;
                return <li key={i}>{url
                  ? <a href={url} target="_blank" rel="noreferrer" className="font-medium text-blue no-underline">{label}</a>
                  : <span>{label}</span>}</li>;
              })}
            </ul>
            : <p>
              Based on {report.evidence_ids.length} finding{report.evidence_ids.length === 1 ? "" : "s"} from the work packages.{" "}
              <Link href={`${V2}/projects/${projectId}/evidence`} className="font-medium text-blue no-underline">
                View the evidence
              </Link>
            </p>}
      </Section>
    </>}
    {report.status === "approved" && report.approved_at && <p className="mt-4 text-xs text-[#667085]">
      Approved {new Date(report.approved_at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}.
    </p>}
  </div>;
}

/**
 * The final document section for the project page. Loads the decision report; renders nothing
 * until one exists (the pipeline's synthesis step creates it), so the section appears exactly
 * when the full research completes. `refreshKey` lets the overview reload it after a run ends.
 */
export default function FinalDocumentPanel({ projectId, refreshKey = 0 }: { projectId: string; refreshKey?: number }) {
  const [report, setReport] = useState<DecisionReport | null>(null);
  const [finalDocument, setFinalDocument] = useState<FinalDocumentData | string | null>(null);
  const [note, setNote] = useState("");
  const [approving, setApproving] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    if (typeof api.decision !== "function") return;
    api.decision(projectId)
      .then((d) => {
        setReport(d.report);
        setFinalDocument(d.final_document ?? d.report?.final_document ?? null);
        setNote(d.limitations_note ?? "");
      })
      .catch(() => { /* no final document section until the report loads */ });
  }, [projectId]);
  useEffect(() => { load(); }, [load, refreshKey]);

  if (!report) return null;

  const approve = async () => {
    setError("");
    setApproving(true);
    try {
      const d = await api.decisionApprove(projectId, report.id);
      setReport(d.report);
      setFinalDocument(d.final_document ?? d.report?.final_document ?? finalDocument);
      if (d.limitations_note) setNote(d.limitations_note);
    } catch {
      setError("The final document could not be approved just now.");
    } finally {
      setApproving(false);
    }
  };

  return <section className="w-full rounded-[20px] border border-[#EDEDF0] bg-white p-5">
    <div className="flex flex-wrap items-center gap-3">
      <h2 className="text-lg font-semibold text-[#101D37]">Final judge document</h2>
      <span className="flex-1" />
      <Link href={`${V2}/projects/${projectId}/final-document`}
        className="rounded-[10px] border border-[#EDEDF0] bg-white px-4 py-2 text-sm font-semibold text-[#101D37] no-underline">
        Open final document
      </Link>
    </div>
    <p className="mt-1 text-sm text-[#667085]">
      The closing feasibility document from the full research — Model A, Model B and the Judge,
      brought together. It stays a draft until a person approves it.
    </p>
    <div className="mt-4">
      <FinalDocumentView projectId={projectId} report={report} finalDocument={finalDocument}
        limitationsNote={note} onApprove={() => void approve()} approving={approving} />
    </div>
    {error && <p className={`${calmNote} mt-3`}>
      {error} <button type="button" className="ml-2 font-semibold" onClick={() => void approve()}>Try again</button>
    </p>}
  </section>;
}
