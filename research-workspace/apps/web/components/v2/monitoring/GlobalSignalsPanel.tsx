"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import type { MonitoringOverview } from "@/lib/types";
import { V2 } from "@/lib/v2/routes";

const CATEGORY_LABEL: Record<string, string> = {
  academic: "Academic", standards: "Standards", industry: "Industry",
  manufacturer: "Manufacturer", commercial: "Commercial",
};
const chip = "rounded-full bg-[#F2F4F7] px-2.5 py-0.5 text-xs font-medium text-[#344054]";
const card = "rounded-xl border border-[#E4E7EC] bg-white p-4 sm:p-5";

export default function GlobalSignalsPanel() {
  const [data, setData] = useState<MonitoringOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [category, setCategory] = useState<string>("all");
  const [onlyUnread, setOnlyUnread] = useState(false);

  const load = useCallback(() => {
    api.monitoringOverview()
      .then((d) => { setData(d); setError(null); })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load signals. Please try again."));
  }, []);
  useEffect(() => { load(); }, [load]);

  if (!data && !error) return <p className="text-sm text-[#667085]">Loading signals...</p>;
  const signals = (data?.signals ?? []).filter((s) =>
    (category === "all" || s.category === category) && (!onlyUnread || s.status === "unread"));

  return (
    <div className="flex w-full flex-col gap-5">
      {error && (
        <div className="rounded-xl border border-[#E4E7EC] bg-[#F9FAFB] px-3 py-2 text-sm text-[#344054]">
          {error} <button type="button" className="ml-2 font-semibold" onClick={load}>Try again</button>
        </div>
      )}

      <section className={card}>
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-base font-semibold text-[#101D37]">All projects</h2>
          {data && <span className={chip}>{data.counts.unread} unread</span>}
          {data && <span className={chip}>{data.counts.total} signals</span>}
          {data && <span className={chip}>{data.counts.projects} projects</span>}
        </div>
        <p className="mt-2 text-sm text-[#667085]">
          New evidence creates a review signal only. It never changes findings or a decision by itself.
          Open a project to check for new evidence, mark signals read, or see its decision report.
        </p>
        {data && data.projects.length === 0 ? (
          <p className="mt-3 text-sm text-[#667085]">No projects yet.</p>
        ) : data && (
          <ul className="mt-3 grid w-full grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
            {data.projects.map((p) => (
              <li key={p.id} className="rounded-xl border border-[#EAECF0] p-4">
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
                </div>
                <p className="mt-2 text-xs text-[#667085]">
                  {p.last_checked_at ? `Last checked ${new Date(p.last_checked_at).toLocaleString()}.` : "Not checked yet."}
                  {p.next_check_at ? ` Next ${new Date(p.next_check_at).toLocaleString()}.` : ""}
                </p>
              </li>
            ))}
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
            No signals yet. Open a project above and use “Check for new evidence now”.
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
                  {s.affected_item_ids.length > 0 && (
                    <span className={chip}>may affect {s.affected_item_ids.length} finding(s)</span>
                  )}
                  <span className="text-xs text-[#667085]">{new Date(s.created_at).toLocaleString()}</span>
                </div>
                {s.source_url ? (
                  <a href={s.source_url} target="_blank" rel="noreferrer"
                     className="text-sm font-medium text-[#101D37] no-underline hover:text-blue">{s.title}</a>
                ) : (
                  <span className="text-sm font-medium text-[#101D37]">{s.title}</span>
                )}
                {s.detail && <p className="text-sm text-[#667085]">{s.detail}</p>}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
