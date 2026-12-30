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

const BLUE = "#285CE0";
const GRID = "#EDEDF0";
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
          <span className="h-2.5 flex-1 overflow-hidden rounded-full bg-[#F2F4F7]">
            <span className="block h-full rounded-full bg-blue" style={{ width: `${(r.n / max) * 100}%` }} />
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
            <div className={`w-full rounded-t ${c.count > 0 ? "bg-blue" : "bg-[#F2F4F7]"}`}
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
            className="rounded-[10px] border border-[#EDEDF0] px-2 py-2 text-center"
            style={{ backgroundColor: n === 0 ? "#FAFAFA" : `rgba(40,92,224,${alpha})` }}>
            <p className={`text-[11px] font-semibold ${alpha > 0.55 ? "text-white" : "text-[#344054]"}`}>
              {CATEGORY_LABEL[c]}
            </p>
            <p className={`text-sm font-semibold ${alpha > 0.55 ? "text-white" : "text-[#101D37]"}`}>{n}</p>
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
    : a.severity === "low" ? "bg-[#F2F4F7] text-[#475467]" : "bg-[#EFF4FF] text-blue";
  const chip = "rounded-md px-2 py-1 text-xs font-medium";
  return (
    <>
      <span className={`${chip} ${sev}`}>Review: {a.severity}</span>
      <span className={`${chip} bg-[#F2F4F7] text-[#475467]`}>Relevance: {a.relevance}</span>
      <span className={`${chip} bg-[#F2F4F7] text-[#475467]`}>Confidence: {a.confidence}</span>
    </>
  );
}

/* ---- Shared panel styles: the same card / chip / button language as the project
   overview, dashboard, evidence and knowledge pages (rounded-[20px] card, #EDEDF0
   border, text-lg heading, rounded-md chips, blue accent). New panels use these
   so they sit inside the old design instead of beside it. ---- */
export const PANEL_CARD = "rounded-[20px] border border-[#EDEDF0] bg-white p-5";
export const PANEL_H2 = "text-lg font-semibold text-[#101D37]";
export const PANEL_CHIP = "rounded-md bg-[#F2F4F7] px-2 py-1 text-xs font-medium text-[#475467]";
export const PANEL_CHIP_ACTIVE = "rounded-md bg-[#EFF4FF] px-2 py-1 text-xs font-medium text-blue";
export const PANEL_BTN =
  "rounded-[10px] border border-[#EDEDF0] bg-white px-4 py-2 text-sm font-semibold text-[#101D37] disabled:opacity-60";
export const PANEL_BTN_PRIMARY =
  "rounded-[10px] bg-blue px-4 py-2 text-sm font-semibold text-white disabled:opacity-60";
export const PANEL_SELECT =
  "rounded-[10px] border border-[#EDEDF0] bg-white px-2 py-1.5 text-sm font-medium text-[#101D37]";
export const PANEL_NOTE =
  "rounded-[10px] border border-[#EDEDF0] bg-[#FAFAFA] px-3 py-2 text-sm text-[#344054]";

/** Source-count target range per category. The server may send its own targets
    (source_targets); these are the fallback the panels report against. */
export const SOURCE_TARGETS: Record<string, { min: number; max: number }> = {
  academic: { min: 30, max: 50 },
  standards: { min: 8, max: 15 },
  industry: { min: 10, max: 15 },
  manufacturer: { min: 5, max: 10 },
  commercial: { min: 5, max: 10 },
};

type TargetInput = { min: number; max: number } | [number, number] | undefined;
const targetOf = (t: TargetInput, key: string) => {
  if (Array.isArray(t)) return { min: t[0], max: t[1] };
  if (t && typeof t.min === "number" && typeof t.max === "number") return t;
  return SOURCE_TARGETS[key];
};

/**
 * Sources collected per category against its target range: count, target and a
 * progress bar in the old design language. The bar fills towards the top of the
 * range; reaching the bottom of the range is what "on target" means here.
 */
export function SourceTargets({ counts, targets }: {
  counts: Record<string, number>;
  targets?: Partial<Record<string, TargetInput>> | null;
}) {
  return (
    <div>
      <h3 className="text-sm font-semibold text-[#101D37]">Sources by category</h3>
      <p className="mt-1 text-xs text-[#667085]">
        Sources collected against the target range for each category.
      </p>
      <ul className="mt-3 grid w-full grid-cols-1 gap-x-8 gap-y-3 sm:grid-cols-2">
        {CATEGORIES.map((c) => {
          const n = counts[c] ?? 0;
          const t = targetOf(targets?.[c], c);
          const pct = Math.min(100, Math.round((n / Math.max(1, t.max)) * 100));
          const onTarget = n >= t.min;
          return (
            <li key={c}>
              <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
                <span className="font-medium text-[#344054]">{CATEGORY_LABEL[c]}</span>
                <span className="text-xs text-[#667085]">
                  <span className="font-semibold text-[#101D37]">{n}</span>
                  {` of ${t.min}–${t.max} target`}
                  {onTarget ? " · on target" : ""}
                </span>
              </div>
              <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-[#F2F4F7]"
                role="progressbar" aria-label={`${CATEGORY_LABEL[c]} sources`}
                aria-valuenow={n} aria-valuemin={0} aria-valuemax={t.max}>
                <div className="h-full rounded-full bg-blue" style={{ width: `${pct}%` }} />
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/**
 * The model assessment on a signal card: summary, impact and which model wrote
 * it. A signal with no assessment yet says so calmly instead of leaving a gap.
 */
export function SignalAssessmentBlock({ assessment, detail }: {
  assessment?: {
    summary: string; impact: string | null; severity: string;
    relevance: string; confidence: string; model?: string;
  } | null;
  detail?: string | null;
}) {
  if (!assessment) {
    return (
      <div className="mt-1 rounded-[10px] border border-[#EDEDF0] bg-[#FAFAFA] px-3 py-2">
        <p className="text-sm text-[#667085]">
          Assessment pending — the model has not assessed this signal yet.
        </p>
        {detail && <p className="mt-1 text-sm text-[#667085]">{detail}</p>}
      </div>
    );
  }
  return (
    <div className="mt-1">
      <p className="text-sm leading-[1.5] text-[#344054]">{assessment.summary}</p>
      {assessment.impact && (
        <p className="mt-1 text-sm text-[#667085]">Impact: {assessment.impact}</p>
      )}
      <p className="mt-1 text-xs text-[#667085]">
        Severity {assessment.severity} · relevance {assessment.relevance} · confidence{" "}
        {assessment.confidence}
        {assessment.model ? ` · assessed by ${assessment.model}` : ""}
      </p>
    </div>
  );
}
