"use client";

/** Signals radar: category axes, signal strength plotted as a filled web, angle bars,
 *  a 14-day timeline and a category heat strip. Pure SVG, no chart library.
 *  Empty data renders an honest empty web — never invented points. */

export const CATEGORIES = ["academic", "standards", "industry", "manufacturer", "commercial"] as const;
export const CATEGORY_LABEL: Record<string, string> = {
  academic: "Academic", standards: "Standards", industry: "Industry",
  manufacturer: "Manufacturer", commercial: "Commercial",
};
export const ANGLE_LABEL: Record<string, string> = {
  core: "Core topic", technical: "Technical", standards: "Standards",
  manufacturing: "Manufacturing", commercial: "Commercial", risk: "Risk", industry: "Industry / field",
};

const BLUE = "#175CD3";
const GRID = "#D0D5DD";
const LABEL = "#344054";
const MUTED = "#667085";

export function RadarChart({
  values, sources, size = 320,
}: {
  /** signal counts per category */
  values: Record<string, number>;
  /** source counts per category (outer context ring labels) */
  sources?: Record<string, number>;
  size?: number;
}) {
  const cx = size / 2, cy = size / 2, rMax = size / 2 - 52;
  const max = Math.max(1, ...CATEGORIES.map((c) => values[c] ?? 0));
  const point = (i: number, frac: number) => {
    const a = (Math.PI * 2 * i) / CATEGORIES.length - Math.PI / 2;
    return [cx + rMax * frac * Math.cos(a), cy + rMax * frac * Math.sin(a)] as const;
  };
  const ring = (frac: number) =>
    CATEGORIES.map((_, i) => point(i, frac).join(",")).join(" ");
  const web = CATEGORIES.map((c, i) => point(i, (values[c] ?? 0) / max).join(",")).join(" ");
  const hasAny = CATEGORIES.some((c) => (values[c] ?? 0) > 0);
  // Side axis labels ("0 signals · 0 sources") are wider than the chart, so the
  // viewBox carries horizontal padding — otherwise they clip at the card edge.
  const padX = 68, padY = 18;
  return (
    <svg viewBox={`${-padX} ${-padY} ${size + padX * 2} ${size + padY * 2}`}
      className="mx-auto w-full max-w-[456px]" role="img"
      aria-label="Signals radar by evidence category">
      {[0.25, 0.5, 0.75, 1].map((f) => (
        <polygon key={f} points={ring(f)} fill="none" stroke={GRID} strokeWidth="1" />
      ))}
      {CATEGORIES.map((c, i) => {
        const [x, y] = point(i, 1);
        const [lx, ly] = point(i, 1.22);
        return (
          <g key={c}>
            <line x1={cx} y1={cy} x2={x} y2={y} stroke={GRID} strokeWidth="1" />
            <text x={lx} y={ly - 4} textAnchor="middle" fontSize="11" fontWeight="600" fill={LABEL}>
              {CATEGORY_LABEL[c]}
            </text>
            <text x={lx} y={ly + 10} textAnchor="middle" fontSize="10" fill={MUTED}>
              {values[c] ?? 0} signal{(values[c] ?? 0) === 1 ? "" : "s"}
              {sources ? ` · ${sources[c] ?? 0} sources` : ""}
            </text>
          </g>
        );
      })}
      {hasAny ? (
        <>
          <polygon points={web} fill={BLUE} fillOpacity="0.18" stroke={BLUE} strokeWidth="2" />
          {CATEGORIES.map((c, i) => {
            const [x, y] = point(i, (values[c] ?? 0) / max);
            return <circle key={c} cx={x} cy={y} r="4" fill={BLUE} />;
          })}
        </>
      ) : (
        <text x={cx} y={cy + 4} textAnchor="middle" fontSize="12" fill={MUTED}>
          No signals yet
        </text>
      )}
    </svg>
  );
}

export function AngleBars({ angles }: { angles: Record<string, number> }) {
  const rows = Object.entries(ANGLE_LABEL)
    .map(([key, label]) => ({ key, label, n: angles[key] ?? 0 }))
    .filter((r) => r.n > 0);
  if (rows.length === 0) {
    return <p className="text-sm text-[#667085]">No signals by search angle yet. Run a check and the angles that find new evidence will show here.</p>;
  }
  const max = Math.max(...rows.map((r) => r.n));
  return (
    <ul className="flex flex-col gap-2">
      {rows.map((r) => (
        <li key={r.key} className="flex items-center gap-3 text-sm">
          <span className="w-32 shrink-0 text-[#344054]">{r.label}</span>
          <span className="h-2.5 flex-1 overflow-hidden rounded-full bg-[#EAECF0]">
            <span className="block h-full rounded-full bg-[#175CD3]" style={{ width: `${(r.n / max) * 100}%` }} />
          </span>
          <span className="w-8 text-right font-semibold text-[#101D37]">{r.n}</span>
        </li>
      ))}
    </ul>
  );
}

export function Timeline({ byDay, days = 14 }: { byDay: { day: string; count: number }[]; days?: number }) {
  const map = new Map(byDay.map((d) => [d.day, d.count]));
  const cols: { day: string; count: number }[] = [];
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(Date.now() - i * 86400000);
    const key = d.toISOString().slice(0, 10);
    cols.push({ day: key, count: map.get(key) ?? 0 });
  }
  const max = Math.max(1, ...cols.map((c) => c.count));
  const total = cols.reduce((a, c) => a + c.count, 0);
  return (
    <div>
      <div className="flex h-24 items-end gap-1" role="img" aria-label={`Signals in the last ${days} days`}>
        {cols.map((c) => (
          <div key={c.day} className="flex flex-1 flex-col items-center justify-end gap-1" title={`${c.day}: ${c.count}`}>
            <span className="text-[10px] font-medium text-[#667085]">{c.count > 0 ? c.count : ""}</span>
            <div className={`w-full rounded-t ${c.count > 0 ? "bg-[#175CD3]" : "bg-[#EAECF0]"}`}
              style={{ height: `${Math.max(4, (c.count / max) * 72)}px` }} />
          </div>
        ))}
      </div>
      <p className="mt-1 text-xs text-[#667085]">
        Last {days} days · {total} signal{total === 1 ? "" : "s"}
        {total === 0 ? " — quiet period, nothing new found." : ""}
      </p>
    </div>
  );
}

export function HeatStrip({ values }: { values: Record<string, number> }) {
  const max = Math.max(1, ...CATEGORIES.map((c) => values[c] ?? 0));
  return (
    <div className="grid grid-cols-5 gap-1.5" role="img" aria-label="Category heat strip">
      {CATEGORIES.map((c) => {
        const n = values[c] ?? 0;
        const alpha = n === 0 ? 0 : 0.15 + 0.75 * (n / max);
        return (
          <div key={c} title={`${CATEGORY_LABEL[c]}: ${n}`}
            className="rounded-lg border border-[#EAECF0] px-2 py-2 text-center"
            style={{ backgroundColor: n === 0 ? "#F9FAFB" : `rgba(23,92,211,${alpha})` }}>
            <p className={`text-[11px] font-semibold ${alpha > 0.55 ? "text-white" : "text-[#344054]"}`}>
              {CATEGORY_LABEL[c]}
            </p>
            <p className={`text-sm font-bold ${alpha > 0.55 ? "text-white" : "text-[#101D37]"}`}>{n}</p>
          </div>
        );
      })}
    </div>
  );
}

export function AssessmentChips({ a }: {
  a: { severity: string; relevance: string; confidence: string; model?: string };
}) {
  const sev = a.severity === "high" ? "bg-[#FFFAEB] text-[#B54708]"
    : a.severity === "low" ? "bg-[#F2F4F7] text-[#344054]" : "bg-[#EFF8FF] text-[#1849A9]";
  const chip = "rounded-full px-2.5 py-0.5 text-xs font-medium";
  return (
    <>
      <span className={`${chip} ${sev}`}>Review: {a.severity}</span>
      <span className={`${chip} bg-[#F2F4F7] text-[#344054]`}>Relevance: {a.relevance}</span>
      <span className={`${chip} bg-[#F2F4F7] text-[#344054]`}>Confidence: {a.confidence}</span>
    </>
  );
}
