"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { DecisionReport, MonitoringDashboard } from "@/lib/types";
import { ANGLE_LABEL, AssessmentChips, AngleBars, HeatStrip, RadarChart, Timeline } from "./Radar";

const CATEGORY_LABEL: Record<string, string> = {
  academic: "Academic", standards: "Standards", industry: "Industry",
  manufacturer: "Manufacturer", commercial: "Commercial",
};
const REC_LABEL: Record<string, string> = {
  go: "Go", conditional_go: "Conditional Go", no_go: "No-Go",
};

const chip = "rounded-full bg-[#F2F4F7] px-2.5 py-0.5 text-xs font-medium text-[#344054]";
const btn = "rounded-[10px] border border-[#D0D5DD] bg-white px-3 py-1.5 text-sm font-semibold text-[#344054] hover:bg-[#F2F4F7] disabled:opacity-50";
const card = "rounded-xl border border-[#E4E7EC] bg-white p-4";

export default function MonitoringPanel({ id }: { id: string }) {
  const [data, setData] = useState<MonitoringDashboard | null>(null);
  const [report, setReport] = useState<DecisionReport | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [category, setCategory] = useState<string>("all");

  const load = useCallback(() => {
    api.monitoring(id).then((d) => { setData(d); setError(null); })
      .catch(() => setError("Could not load monitoring just now. Please try again."));
    api.decision(id).then((d) => { setReport(d.report); setNote(d.limitations_note); }).catch(() => {});
  }, [id]);
  useEffect(() => { load(); }, [load]);

  const act = async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key);
    try { await fn(); load(); }
    catch { setError("That did not work just now. Please try again."); }
    finally { setBusy(null); }
  };

  if (!data && !error) return <p className="text-sm text-[#667085]">Loading monitoring...</p>;
  const signals = (data?.signals ?? []).filter((s) => category === "all" || s.category === category);

  return (
    <div className="flex w-full flex-col gap-5">
      {error && (
        <div className="rounded-xl border border-[#E4E7EC] bg-[#F9FAFB] px-3 py-2 text-sm text-[#344054]">
          {error} <button type="button" className="ml-2 font-semibold" onClick={load}>Try again</button>
        </div>
      )}

      <section className={card}>
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-base font-semibold text-[#101D37]">Evidence monitoring</h2>
          {data && <span className={chip}>{data.counts.unread} unread</span>}
          {data && <span className={chip}>{data.counts.last_7_days} new in 7 days</span>}
          <span className="flex-1" />
          <button type="button" className={btn} disabled={busy !== null}
            onClick={() => act("check", () => api.monitoringCheck(id))}>
            {busy === "check" ? "Checking..." : "Check for new evidence now"}
          </button>
        </div>
        {data && (
          <p className="mt-2 text-sm text-[#667085]">
            {data.settings.enabled ? `Automatic check every ${data.settings.interval_hours} hours.` : "Automatic check is off."}
            {data.settings.last_checked_at && ` Last checked ${new Date(data.settings.last_checked_at).toLocaleString()}.`}
            {data.settings.next_check_at && ` Next ${new Date(data.settings.next_check_at).toLocaleString()}.`}
            {data.settings.last_result && ` ${data.settings.last_result}`}
          </p>
        )}
        <p className="mt-1 text-sm text-[#667085]">
          New evidence creates a review signal only. It never changes findings or the decision by itself.
        </p>
        {data && Object.keys(data.source_categories).length > 0 && (
          <div className="mt-3 flex flex-wrap gap-2">
            {Object.entries(data.source_categories).map(([k, n]) => (
              <span key={k} className={chip}>{CATEGORY_LABEL[k] ?? k}: {n} sources</span>
            ))}
          </div>
        )}
        {data && data.signals_by_day.length > 0 && (
          <p className="mt-2 text-xs text-[#667085]">
            Signals by day: {data.signals_by_day.map((d) => `${d.day}: ${d.count}`).join(" · ")}
          </p>
        )}
      </section>

      {data && (
        <section className={card}>
          <h2 className="text-base font-semibold text-[#101D37]">Evidence radar</h2>
          {(data.gates ?? []).map((g, i) => {
            const days = g.target_date
              ? Math.ceil((new Date(g.target_date).getTime() - Date.now()) / 86400000) : null;
            return days !== null && days <= 30 && g.status === "Pending" ? (
              <p key={i} className="mt-2 rounded-lg bg-[#FFFAEB] px-3 py-2 text-sm font-medium text-[#B54708]">
                Decision gate {days < 0 ? "date passed" : `in ${days} day${days === 1 ? "" : "s"}`}: {g.gate_name}
                {data.counts.unread > 0 ? ` — ${data.counts.unread} unread signal(s) to review before it.` : ""}
              </p>
            ) : null;
          })}
          <div className="mt-4 grid w-full grid-cols-1 gap-6 lg:grid-cols-2">
            <div>
              <RadarChart
                values={Object.fromEntries(["academic","standards","industry","manufacturer","commercial"]
                  .map((c) => [c, data.signals.filter((x) => x.category === c).length]))}
                sources={data.source_categories} />
              <div className="mt-3">
                <HeatStrip values={Object.fromEntries(["academic","standards","industry","manufacturer","commercial"]
                  .map((c) => [c, data.signals.filter((x) => x.category === c).length]))} />
              </div>
            </div>
            <div className="flex flex-col gap-5">
              <div>
                <h3 className="mb-2 text-sm font-semibold text-[#101D37]">Search angles finding evidence</h3>
                <AngleBars angles={data.signals.reduce<Record<string, number>>((acc, x) => {
                  if (x.angle) acc[x.angle] = (acc[x.angle] ?? 0) + 1;
                  return acc;
                }, {})} />
              </div>
              <div>
                <h3 className="mb-2 text-sm font-semibold text-[#101D37]">Signal timeline</h3>
                <Timeline byDay={data.signals_by_day} />
              </div>
            </div>
          </div>
        </section>
      )}

      <section className={card}>
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-base font-semibold text-[#101D37]">Signals</h2>
          <span className="flex-1" />
          {["all", ...Object.keys(CATEGORY_LABEL)].map((c) => (
            <button key={c} type="button" onClick={() => setCategory(c)}
              className={category === c ? `${chip} bg-[#EFF8FF] text-[#1849A9]` : chip}>
              {c === "all" ? "All" : CATEGORY_LABEL[c]}
            </button>
          ))}
        </div>
        {signals.length === 0 ? (
          <p className="mt-3 text-sm text-[#667085]">No signals yet. Run a check to look for new evidence.</p>
        ) : (
          <ul className="mt-3 flex flex-col divide-y divide-[#EAECF0]">
            {signals.map((s) => (
              <li key={s.id} className="flex flex-col gap-1 py-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className={chip}>{s.status}</span>
                  {s.category && <span className={chip}>{CATEGORY_LABEL[s.category] ?? s.category}</span>}
                  {s.angle && <span className={chip}>{ANGLE_LABEL[s.angle] ?? s.angle} angle</span>}
                  {s.affected_item_ids.length > 0 && (
                    <span className={chip}>may affect {s.affected_item_ids.length} finding(s)</span>
                  )}
                  {s.assessment && <AssessmentChips a={s.assessment} />}
                  <span className="text-xs text-[#667085]">{new Date(s.created_at).toLocaleString()}</span>
                </div>
                {s.source_url ? (
                  <a href={s.source_url} target="_blank" rel="noreferrer"
                     className="text-sm font-medium text-[#101D37] no-underline hover:text-blue">{s.title}</a>
                ) : (
                  <span className="text-sm font-medium text-[#101D37]">{s.title}</span>
                )}
                {s.assessment ? (
                  <>
                    <p className="text-sm text-[#344054]">{s.assessment.summary}</p>
                    {s.assessment.impact && <p className="text-sm text-[#667085]">Impact: {s.assessment.impact}</p>}
                  </>
                ) : s.detail && <p className="text-sm text-[#667085]">{s.detail}</p>}
                {s.affected_item_ids.length > 0 && data?.affected_findings && (
                  <ul className="mt-1 flex flex-col gap-1">
                    {s.affected_item_ids.map((fid) => {
                      const f = data.affected_findings?.[fid];
                      return f ? (
                        <li key={fid} className="rounded-lg bg-[#F9FAFB] px-3 py-2 text-xs text-[#344054]">
                          <span className="font-semibold">Finding:</span> {f.claim_text}
                          {f.technology && <> · {f.technology}</>}
                          {f.operating_conditions && <> · {f.operating_conditions}</>}
                          {f.confidence && <> · confidence {f.confidence}</>}
                        </li>
                      ) : null;
                    })}
                  </ul>
                )}
                <div className="flex gap-2">
                  {s.status === "unread" && (
                    <button type="button" className={btn} disabled={busy !== null}
                      onClick={() => act(s.id, () => api.signalStatus(id, s.id, "read"))}>Mark read</button>
                  )}
                  {s.status !== "dismissed" && (
                    <button type="button" className={btn} disabled={busy !== null}
                      onClick={() => act(s.id, () => api.signalStatus(id, s.id, "dismissed"))}>Dismiss</button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className={card}>
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-base font-semibold text-[#101D37]">Decision report</h2>
          {report && <span className={chip}>{REC_LABEL[report.recommendation]}</span>}
          {report && <span className={chip}>{report.status === "approved" ? "Approved" : "Draft — needs human approval"}</span>}
          <span className="flex-1" />
          <button type="button" className={btn} disabled={busy !== null}
            onClick={() => act("gen", async () => {
              const d = await api.decisionGenerate(id); setReport(d.report); setNote(d.limitations_note);
            })}>
            {busy === "gen" ? "Generating..." : "Generate from approved findings"}
          </button>
          {report && report.status === "draft" && (
            <button type="button" className={btn} disabled={busy !== null}
              onClick={() => act("approve", async () => {
                const d = await api.decisionApprove(id, report.id); setReport(d.report);
              })}>
              Approve decision
            </button>
          )}
        </div>
        {report ? (
          <>
            <p className="mt-3 text-sm text-[#344054]">{report.summary}</p>
            <h3 className="mt-4 text-sm font-semibold text-[#101D37]">Risk register</h3>
            <ul className="mt-2 flex flex-col gap-2">
              {report.risks.map((r, i) => (
                <li key={i} className="text-sm text-[#344054]">
                  <span className={chip}>{r.severity}</span> <strong>{r.risk}:</strong> {r.detail}
                </li>
              ))}
            </ul>
            <p className="mt-3 text-xs text-[#667085]">
              Based on {report.evidence_ids.length} finding(s). {note}
            </p>
          </>
        ) : (
          <p className="mt-3 text-sm text-[#667085]">
            No decision report yet. Generate one from the project findings; a human must approve it before it is final.
          </p>
        )}
      </section>
    </div>
  );
}
