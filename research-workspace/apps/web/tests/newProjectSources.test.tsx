import { describe, expect, it, vi } from "vitest";
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(), usePathname: () => "/projects/new", useRouter: () => ({ push: () => {} }) }));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("@/lib/api", () => ({
  api: { people: vi.fn(async () => []), projectIntake: vi.fn(), discoverStandalone: vi.fn() },
}));

import { defaultSourceQuery } from "@/components/v2/projects/NewProjectFlow";

// Live-test regression (30 Nov 2026): the Sources step prefilled the search box with the project
// NAME — "Test 4-point Check 30 Nov: What Are" — and the first results were irrelevant
// (compliance checking, drug checking). The name is a 7-word truncation of the idea, never the topic.
describe("defaultSourceQuery", () => {
  const liveDraft = {
    name: "Test 4-point Check 30 Nov: What Are",
    objective: "Assess what solid-state batteries can do for electric vehicles by 2030",
    background: "Test 4-point check 30 Nov: what are solid-state batteries?",
  };
  const livePrompt = "Test 4-point check 30 Nov: what are solid-state batteries for electric vehicles?";

  it("prefers the charter objective over the truncated project name", () => {
    expect(defaultSourceQuery(liveDraft, livePrompt)).toBe(liveDraft.objective);
  });

  it("falls back to the raw idea when the objective is empty", () => {
    expect(defaultSourceQuery({ ...liveDraft, objective: "" }, livePrompt)).toBe(livePrompt);
  });

  it("falls back to the background when both objective and idea are empty", () => {
    expect(defaultSourceQuery({ ...liveDraft, objective: "", background: "  background text  " }, "   ")).toBe("background text");
  });

  it("uses the name only as a last resort", () => {
    expect(defaultSourceQuery({ name: "Some Name", objective: "", background: "" }, "")).toBe("Some Name");
  });

  it("treats a whitespace-only objective as empty", () => {
    expect(defaultSourceQuery({ ...liveDraft, objective: "   " }, livePrompt)).toBe(livePrompt);
  });

  it("returns an empty query when nothing topical exists", () => {
    expect(defaultSourceQuery({ name: "", objective: "", background: "" }, "")).toBe("");
  });
});
