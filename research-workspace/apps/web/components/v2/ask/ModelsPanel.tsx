"use client";

import type { AskResult, ModelBreakdown } from "@/lib/types";

/*
 * What each model found, as counts only: the claims themselves are the Answer list above,
 * shown once. Repeating each model's claims here showed the same findings three times.
 */
const ROLES: { key: "model_a" | "model_b"; title: string; role: string }[] = [
  { key: "model_a", title: "Model A", role: "Lead research scientist" },
  { key: "model_b", title: "Model B", role: "Speed auditor" },
];

const INSUFFICIENT = "insufficient_source_evidence";

export default function ModelsPanel({ models }: { models: NonNullable<AskResult["models"]> }) {
  return (
    <section aria-label="Model A and Model B" className="flex flex-col gap-2">
      <h3 className="text-sm font-semibold text-[#101D37]">What each model found</h3>
      <div className="grid gap-3 md:grid-cols-2">
        {ROLES.map(({ key, title, role }) => {
          const m = models[key];
          if (!m) return null;
          return <ModelColumn key={key} title={title} role={role} m={m} />;
        })}
      </div>
    </section>
  );
}

function ModelColumn({ title, role, m }: { title: string; role: string; m: ModelBreakdown }) {
  // Counts from the stored claims when there are any, so the number always matches the
  // claims the run actually kept; the server totals stand when no claims were stored.
  const verified = m.claims.length > 0 ? m.claims.filter((c) => c.verified).length : m.verified;
  const purged = m.claims.length > 0 ? m.claims.filter((c) => !c.verified).length : m.purged;
  const total = verified + purged;
  const insufficient = m.status === INSUFFICIENT;
  return (
    <article aria-label={`${title}: ${role}`} className="flex flex-col gap-2 rounded-xl border border-[#EDEDF0] bg-[#FAFAFA] p-3">
      <header className="flex flex-wrap items-baseline justify-between gap-2">
        <h4 className="text-sm font-semibold text-[#101D37]">{title}</h4>
        <span className="text-xs text-body">{role}</span>
      </header>
      {insufficient ? (
        <p className="text-xs leading-[1.5] text-[#B54708]">
          Found insufficient evidence in the sources{m.notes ? `: ${m.notes}` : "."}
        </p>
      ) : (
        <p className="text-xs leading-[1.5] text-body">
          {verified} of {total} claim{total === 1 ? "" : "s"} verified against the source text
          {purged ? `, ${purged} removed` : ""}.
        </p>
      )}
    </article>
  );
}
