"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { CATEGORY_LABEL } from "@/components/v2/monitoring/Radar";
import { api } from "@/lib/api";
import { V2 } from "@/lib/v2/routes";

/** The source categories a research run may draw on (the same five the evidence carries). */
export const SOURCE_CATEGORIES = ["academic", "standards", "industry", "manufacturer", "commercial"] as const;
/** The scholarly providers a research run may search. Google Scholar is deliberately not one
    of them: it has no official API, so it is shown disabled below rather than faked. */
/** The four search providers are on by default; Unpaywall only resolves open-access PDFs
    for papers already found, so it starts off (the server's stored default). */
export const DEFAULT_PROVIDERS = ["openalex", "europepmc", "crossref", "semantic_scholar"];
export const SOURCE_PROVIDERS: { id: string; label: string; hint?: string }[] = [
  { id: "openalex", label: "OpenAlex" },
  { id: "europepmc", label: "Europe PMC" },
  { id: "crossref", label: "Crossref" },
  { id: "semantic_scholar", label: "Semantic Scholar" },
  { id: "unpaywall", label: "Unpaywall", hint: "open-access PDFs" },
];

const calmNote = "rounded-[12px] border border-[#E4E7EC] bg-[#F9FAFB] px-3 py-2 text-sm text-[#344054]";

/**
 * Which sources this project's research may use: categories and providers, saved on the
 * project's research settings. Everything starts selected (the stored default); unchecking
 * narrows the next runs. The papers a run actually reads land in the project's evidence and
 * the Knowledge Library, both linked below the checkboxes.
 */
export default function SourceSelection({ projectId }: { projectId: string }) {
  const [categories, setCategories] = useState<string[]>([...SOURCE_CATEGORIES]);
  const [providers, setProviders] = useState<string[]>([...DEFAULT_PROVIDERS]);
  const [loaded, setLoaded] = useState(false);
  const [saving, setSaving] = useState(false);
  const [note, setNote] = useState("");
  const [dirty, setDirty] = useState(false);

  // The stored selection, when the project has one. A failed read keeps the all-selected
  // default on screen — the checkboxes still work and Save still writes.
  useEffect(() => {
    let live = true;
    if (typeof api.project !== "function") { setLoaded(true); return; }
    api.project(projectId)
      .then((p) => {
        if (!live) return;
        const rs = p.research_settings;
        if (Array.isArray(rs?.categories)) setCategories(rs.categories);
        if (Array.isArray(rs?.providers)) {
          // Older screens wrote europe_pmc; the server's id is europepmc.
          setProviders(rs.providers.map((id) => (id === "europe_pmc" ? "europepmc" : id)));
        }
      })
      .catch(() => { /* defaults stand */ })
      .finally(() => { if (live) setLoaded(true); });
    return () => { live = false; };
  }, [projectId]);

  const toggle = (list: string[], set: (v: string[]) => void, id: string, on: boolean) => {
    set(on ? [...list, id] : list.filter((x) => x !== id));
    setDirty(true);
    setNote("");
  };

  const save = async () => {
    setSaving(true);
    setNote("");
    try {
      const result = await api.updateResearchSettings(projectId, { categories, providers });
      const stored = result.research_settings;
      // Older servers ignore the two new fields instead of storing them; say so plainly
      // rather than claiming a save that did not happen.
      if (Array.isArray(stored?.categories) && Array.isArray(stored?.providers)) {
        setCategories(stored.categories);
        setProviders(stored.providers);
        setDirty(false);
        setNote("Source selection saved. The next research run uses it.");
      } else {
        setNote("The server does not store the source selection yet, so this choice applies to this screen only for now.");
      }
    } catch {
      setNote("The source selection could not be saved just now.");
    } finally {
      setSaving(false);
    }
  };

  const box = "flex items-center gap-2 rounded-[10px] border border-[#EDEDF0] px-3 py-2 text-sm text-[#344054]";

  return <div className="mt-5 border-t border-[#EDEDF0] pt-4">
    <h3 className="text-sm font-semibold text-[#101D37]">Sources for this research</h3>
    <p className="mt-1 text-sm text-[#667085]">
      Choose the source categories and providers the research may search. The four search
      providers and every category start selected; narrow them here.
    </p>
    <div className="mt-3 grid gap-4 md:grid-cols-2">
      <fieldset>
        <legend className="text-xs font-medium text-[#667085]">Categories</legend>
        <div className="mt-2 flex flex-wrap gap-2">
          {SOURCE_CATEGORIES.map((c) => <label key={c} className={box}>
            <input type="checkbox" checked={categories.includes(c)} disabled={!loaded}
              onChange={(e) => toggle(categories, setCategories, c, e.target.checked)} />
            {CATEGORY_LABEL[c] ?? c}
          </label>)}
        </div>
      </fieldset>
      <fieldset>
        <legend className="text-xs font-medium text-[#667085]">Providers</legend>
        <div className="mt-2 flex flex-wrap gap-2">
          {SOURCE_PROVIDERS.map((p) => <label key={p.id} className={box}>
            <input type="checkbox" checked={providers.includes(p.id)} disabled={!loaded}
              onChange={(e) => toggle(providers, setProviders, p.id, e.target.checked)} />
            {p.label}{p.hint && <span className="text-xs text-[#98A2B3]">({p.hint})</span>}
          </label>)}
          <label className={`${box} cursor-not-allowed opacity-60`} title="Google Scholar has no official API, so it cannot be searched">
            <input type="checkbox" checked={false} disabled aria-label="Google Scholar (no official API)" />
            Google Scholar (no official API)
          </label>
        </div>
      </fieldset>
    </div>
    {(categories.length === 0 || providers.length === 0) && <p className="mt-3 text-sm text-[#667085]">
      Nothing is selected in one list — the research would have nowhere to search. Select at
      least one category and one provider.
    </p>}
    <div className="mt-3 flex flex-wrap items-center gap-3">
      <button type="button" onClick={() => void save()} disabled={saving || !loaded || !dirty}
        className="rounded-[10px] border border-[#EDEDF0] bg-white px-4 py-2 text-sm font-semibold text-[#101D37] disabled:opacity-60">
        {saving ? "Saving…" : "Save source selection"}
      </button>
      <span className="text-sm text-[#667085]">
        Selected: {categories.length} of {SOURCE_CATEGORIES.length} categories · {providers.length} of {SOURCE_PROVIDERS.length} providers.
        Papers read for this project appear in its{" "}
        <Link href={`${V2}/projects/${projectId}/evidence`} className="font-medium text-blue no-underline hover:underline">Evidence</Link>
        {" "}and the{" "}
        <Link href={`${V2}/knowledge`} className="font-medium text-blue no-underline hover:underline">Knowledge Library</Link>.
      </span>
    </div>
    {note && <p className={`${calmNote} mt-3`}>
      {note}
      {note.includes("could not be saved") && <button type="button" className="ml-2 font-semibold" onClick={() => void save()}>Try again</button>}
    </p>}
  </div>;
}
