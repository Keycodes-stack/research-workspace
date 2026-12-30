"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import type { MonitoringOverview } from "@/lib/types";
import { V2 } from "@/lib/v2/routes";
import {
  ANGLE_LABEL, AssessmentChips, CATEGORY_LABEL, AngleBars, HeatStrip, RadarChart, Timeline,
} from "./Radar";

const chip = "rounded-full bg-[#F2F4F7] px-2.5 py-0.5 text-xs font-medium text-[#344054]";
const card = "rounded-xl border border-[#E4E7EC] bg-white p-4 sm:p-5";
const btn = "rounded-[10px] border border-[#D0D5DD] bg-white px-3 py-1.5 text-sm font-semibold text-[#344054] hover:bg-[#F2F4F7] disabled:opacity-50";

function gateSoon(target: string | null): string | null {
  if (!target) return null;
  const days = Math.ceil((new Date(target).getTime() - Date.now()) / 86400000);
  if (days < 0) return "Decision gate date passed";
  if (days <= 30) return `Decision gate in ${days} day${days === 1 ? "" : "s"}`;
  return null;
}

export default function GlobalSignalsPanel() {
  const [data, setData] = useState<MonitoringOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [category, setCategory] = useState<string>("all");
  const [onlyUnread, setOnlyUnread] = useState(false);
  const [selected, setSelected] = useState<string>("all");
  const [checking, setChecking] = useState<string | null>(null);
  const [checkMsg, setCheckMsg] = useState<string | null>(null);

  const load = useCallback(() => {
    api.monitoringOverview()
      .then((d) => { setData(d); setError(null); })
      .catch(() => setError("Could not load signals just now. Please try again."));
  }, []);
  useEffect(() => { load(); }, [load]);

  const checkNow = async (pid: string, name: string) => {
    setChecking(pid); setCheckMsg(null);
    try {
      const r = await api.monitoringCheck(pid);
      setCheckMsg(`${name}: check complete — ${r.new_signals} new signal(s) from ${r.relevant ?? 0} relevant papers.`);
      load();
    } catch {
      setCheckMsg(`${name}: the check could not finish just now. Please try again.`);
    } finally { setChecking(null); }
  };

  const radar = useMemo(() => {
    const empty = { categories: {} as Record<string, number>, angles: {} as Record<string, number>,
                    byDay: [] as { day: string; count: number }[], sources: {} as Record<string, number> };
    if (!data?.radar) return empty;
    const ids = selected === "all" ? Object.keys(data.radar) : [selected];
    const dayMap = new Map<string, number>();
    for (const id of ids) {
      const r = data.radar[id];
      if (!r) continue;
      for (const [c, v] of Object.entries(r.categories)) empty.categories[c] = (empty.categories[c] ?? 0) + v.n;
      for (const [a, n] of Object.entries(r.angles)) empty.angles[a] = (empty.angles[a] ?? 0) + n;
      for (const [c, n] of Object.entries(r.sources)) empty.sources[c] = (empty.sources[c] ?? 0) + n;
      for (const d of r.by_day) dayMap.set(d.day, (dayMap.get(d.day) ?? 0) + d.count);
    }
    empty.byDay = [...dayMap.entries()].map(([day, count]) => ({ day, count }));
    return empty;
  }, [data, selected]);

  if (!data && !error) return <p className="text-sm text-[#667085]">Loading signals...</p>;
  const signals = (data?.signals ?? []).filter((s) =>
    (selected === "all" || s.project_id === selected) &&
    (category === "all" || s.category === category) && (!onlyUnread || s.status === "unread"));

  return (
    <div className="flex w-full flex-col gap-5">
      {error && (
        <div className="rounded-xl border border-[#E4E7EC] bg-[#F9FAFB] px-3 py-2 text-sm text-[#344054]">
          {error} <button type="button" className="ml-2 font-semibold" onClick={load}>Try again</button>
        </div>
      )}
      {checkMsg && (
        <div className="rounded-xl border border-[#E4E7EC] bg-[#F9FAFB] px-3 py-2 text-sm text-[#344054]">{checkMsg}</div>
      )}

      <section className={card}>
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-base font-semibold text-[#101D37]">Evidence radar</h2>
          {data && <span className={chip}>{data.counts.unread} unread</span>}
          {data && <span className={chip}>{data.counts.total} signals</span>}
          {data && <span className={chip}>{data.counts.projects} projects</span>}
          <span className="flex-1" />
          <label className="text-sm text-[#344054]">
            Project{" "}
            <select value={selected} onChange={(e) => setSelected(e.target.value)}
              className="rounded-[10px] border border-[#D0D5DD] bg-white px-2 py-1.5 text-sm font-medium">
              <option value="all">All projects</option>
              {(data?.projects ?? []).map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </select>
          </label>
        </div>
        <p className="mt-2 text-sm text-[#667085]">
          New evidence creates a review signal only. It never changes findings or a decision by itself.
          The radar shows where new evidence is appearing; the model assessment on each signal says how
          urgently a human should review it.
        </p>
        <div className="mt-4 grid w-full grid-cols-1 gap-6 lg:grid-cols-2">
          <div>
            <RadarChart values={radar.categories} sources={radar.sources} />
            <div className="mt-3"><HeatStrip values={radar.categories} /></div>
          </div>
          <div className="flex flex-col gap-5">
            <div>
              <h3 className="mb-2 text-sm font-semibold text-[#101D37]">Search angles finding evidence</h3>
              <AngleBars angles={radar.angles} />
            </div>
            <div>
              <h3 className="mb-2 text-sm font-semibold text-[#101D37]">Signal timeline</h3>
              <Timeline byDay={radar.byDay} />
            </div>
          </div>
        </div>
      </section>

      <section className={card}>
        <h2 className="text-base font-semibold text-[#101D37]">Projects</h2>
        {data && data.projects.length === 0 ? (
          <p className="mt-3 text-sm text-[#667085]">No projects yet.</p>
        ) : data && (
          <ul className="mt-3 grid w-full grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
            {data.projects.map((p) => {
              const gate = data.gates?.[p.id];
              const soon = gate ? gateSoon(gate.target_date) : null;
              return (
                <li key={p.id} className={`rounded-xl border p-4 ${soon ? "border-[#FDBA74] bg-[#FFFAEB]" : "border-[#EAECF0]"}`}>
                  <Link href={`${V2}/projects/${p.slug || p.id}/monitoring`}
                    className="text-sm font-semibold text-[#101D37] no-underline hover:text-blue">
                    {p.name}
                  </Link>
                  <div className="mt-2 flex flex-wrap gap-2">
                    <span className={chip}>{p.unread} unread</span>
                    <span className={chip}>{p.total} signals</span>
                    <span className={chip}>
                      {p.enabled === null ? "Monitoring not set up yet"
                        : p.enabled ? `Check every ${p.interval_hours} hours` : "Automatic check off"}
                    </span>
                    {soon && <span className="rounded-full bg-[#FEF0C7] px-2.5 py-0.5 text-xs font-semibold text-[#B54708]">{soon}: {gate?.gate_name}</span>}
                  </div>
                  <p className="mt-2 text-xs text-[#667085]">
                    {p.last_checked_at ? `Last checked ${new Date(p.last_checked_at).toLocaleString()}.` : "Not checked yet."}
                    {p.next_check_at ? ` Next ${new Date(p.next_check_at).toLocaleString()}.` : ""}
                  </p>
                  <button type="button" className={`${btn} mt-3`} disabled={checking !== null}
                    onClick={() => checkNow(p.id, p.name)}>
                    {checking === p.id ? "Checking..." : "Check for new evidence now"}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section className={card}>
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-base font-semibold text-[#101D37]">Signals</h2>
          <span className="flex-1" />
          <button type="button" onClick={() => setOnlyUnread(!onlyUnread)}
            className={onlyUnread ? `${chip} bg-[#EFF8FF] text-[#1849A9]` : chip}>
            Unread only
          </button>
          {["all", ...Object.keys(CATEGORY_LABEL)].map((c) => (
            <button key={c} type="button" onClick={() => setCategory(c)}
              className={category === c ? `${chip} bg-[#EFF8FF] text-[#1849A9]` : chip}>
              {c === "all" ? "All" : CATEGORY_LABEL[c]}
            </button>
          ))}
        </div>
        {signals.length === 0 ? (
          <p className="mt-3 text-sm text-[#667085]">
            No signals yet. Use “Check for new evidence now” on a project above.
          </p>
        ) : (
          <ul className="mt-3 flex flex-col divide-y divide-[#EAECF0]">
            {signals.map((s) => (
              <li key={s.id} className="flex flex-col gap-1 py-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Link href={`${V2}/projects/${s.project_slug || s.project_id}/monitoring`}
                    className="text-xs font-semibold text-blue no-underline">
                    {s.project_name}
                  </Link>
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
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
