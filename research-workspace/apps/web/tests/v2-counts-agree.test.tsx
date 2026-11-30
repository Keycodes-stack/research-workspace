import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

/**
 * Fix 3 — counts disagree (one definition: the list_projects derivation).
 * (a) The project header "Sources" counted Knowledge Library rows (in_library only), so it read 0
 *     for 2 wizard-attached papers and 10 after the run while the work package reported 12.
 *     It must now be attached + retrieved papers per work package — the same count the table below
 *     it shows — and must never read 0 while the runs are still loading.
 * (b) The editable Progress (%) field was seeded from the stored work_packages.progress (0) while
 *     the Progress card read 100% after a finished run. It must show the derived value (100).
 * (c) No project-level % was shown on the project overview. It must show the list_projects
 *     derivation: finished runs count 100, the rest keep their stored progress, averaged.
 */
const mockNav = vi.hoisted(() => ({ pathname: "/projects/p1", params: new URLSearchParams() }));
vi.mock("next/navigation", () => ({
  useSearchParams: () => mockNav.params,
  usePathname: () => mockNav.pathname,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useParams: () => ({ id: "p1" }),
  notFound: () => { throw new Error("NEXT_NOT_FOUND"); },
}));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/image", () => ({ default: ({ alt }: { alt: string }) => <img alt={alt} /> }));
vi.mock("@/components/v2/projects/AttachmentGallery", () => ({ default: () => null }));
vi.mock("@/components/v2/projects/RefinementBar", () => ({ default: () => null }));
vi.mock("@/components/v2/projects/AssessmentCard", () => ({ default: () => null }));

const project = {
  id: "p1", slug: "dna-p1", name: "DNA heat study", mode: "open_discovery",
  meta: { objective: "Recover heat", priority: "High", charter: { type: "Technical", sponsor: "Director", departments: ["Engineering"] } },
};
const workTask: TaskRow = {
  id: "t1", title: "Pilot", status: "draft", created_at: "",
  brief: JSON.stringify({ objective: "Recover heat", approach: "Field test",
    workstream: { owner: "Sara", reviewer: "Ali", department: "Engineering", team: "Heat team", output: "Pilot report", start: "2027-01-10", due: "2027-03-01", dependencies: "Baseline" } }),
  code: "WP-1", lead_id: "Sara", due_date: "2027-03-01", stage: "Discovery", progress: 0, depends_on: ["Baseline"],
};
const secondTask: TaskRow = {
  id: "t2", title: "Costing", status: "draft", created_at: "",
  brief: JSON.stringify({ workstream: { owner: "Sara", department: "Engineering", output: "Cost model" } }),
  code: "WP-2", lead_id: "Sara", due_date: "2027-04-01", stage: "Discovery", progress: 40, depends_on: [],
};
const run = (task_id: string, status: EvidenceRunStatus, papers: number, uploads = 0, code = "WP-1", title = "Pilot"): EvidenceRun => ({
  task_id, status, question: "q", statement: "Both models agree.", papers_read: papers,
  models: {}, error: null, references_added: false, started_at: "2026-11-28T10:00:00Z",
  finished_at: "2026-11-28T11:00:00Z", code, work_package_title: title,
  sources: { papers, uploads },
});
const emptyLibrary: EvidenceLibrary = { summary: { total_sources: 0, claims_supported: 0, need_verification: 0 }, models: {}, runs: [], items: [] };
const libraryWith = (runs: EvidenceRun[]): EvidenceLibrary => ({ ...emptyLibrary, runs });

vi.mock("@/lib/api", () => ({
  api: {
    projects: vi.fn(async () => [project]),
    chats: vi.fn(async () => []),
    sources: vi.fn(async () => []),
    tasks: vi.fn(async () => [workTask]),
    signals: vi.fn(async () => []),
    projectEvidence: vi.fn(async () => emptyLibrary),
    projectGates: vi.fn(async () => []),
    runTaskEvidence: vi.fn(async () => ({ task_id: "t1", status: "queued" })),
    taskProgress: vi.fn(async () => []),
    updateWorkPackage: vi.fn(async () => ({ code: "WP-1", stage: "Discovery", progress: 100 })),
    deleteTask: vi.fn(async () => {}),
    downloadWorkPackageDocument: vi.fn(async () => {}),
    downloadProjectDocument: vi.fn(async () => {}),
  },
  getToken: () => "t", setToken: () => {}, consumeTokenFragment: () => {}, ApiError: class extends Error {}, httpStatusOf: (e: unknown) => (e && typeof e === "object" && "status" in e && typeof (e as { status: unknown }).status === "number" ? (e as { status: number }).status : null),
}));

import V2Frame from "@/components/v2/V2Frame";
import ProjectOverview from "@/components/v2/projects/ProjectOverview";
import WorkPackageOverview from "@/components/v2/projects/WorkPackageOverview";
import { api } from "@/lib/api";
import type { EvidenceLibrary, EvidenceRun, EvidenceRunStatus, SourceRow, TaskRow } from "@/lib/types";

const deferred = <T,>() => {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
};

/** The value shown in a header Stat, found via its label (a <span>; the work-package table header is a <th>). */
const statValue = (label: string) => {
  const el = screen.getAllByText(label).find((n) => n.tagName === "SPAN");
  return el?.previousElementSibling?.textContent ?? null;
};

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  mockNav.pathname = "/projects/p1";
  mockNav.params = new URLSearchParams();
  vi.mocked(api.tasks).mockResolvedValue([workTask]);
  vi.mocked(api.projectEvidence).mockResolvedValue(emptyLibrary);
  vi.mocked(api.sources).mockResolvedValue([]);
});

describe("project overview header Sources (fix 3a)", () => {
  it("counts 2 attached papers while the library is empty, not 0", async () => {
    vi.mocked(api.projectEvidence).mockResolvedValue(libraryWith([run("t1", "not_started", 2)]));
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    await waitFor(() => expect(statValue("Sources")).toBe("2"));
    expect(screen.getByText("2 papers · 0 uploads")).toBeInTheDocument();
  });

  it("counts attached + retrieved (12) after the run, not the 10 library rows", async () => {
    vi.mocked(api.sources).mockResolvedValue(Array.from({ length: 10 }, (_, i): SourceRow => ({ id: `s${i}`, title: `Paper ${i}`, doi: null, filename: null, origin: "openalex", fulltext: "abstract_only", year: 2024, page_count: null, chunks: 1 })));
    vi.mocked(api.projectEvidence).mockResolvedValue(libraryWith([run("t1", "complete", 12)]));
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    await waitFor(() => expect(statValue("Sources")).toBe("12"));
    expect(screen.getByText("12 papers · 0 uploads")).toBeInTheDocument();
  });

  it("shows '—' for Sources while the runs load, never a false 0", async () => {
    const evidence = deferred<ReturnType<typeof libraryWith>>();
    vi.mocked(api.projectEvidence).mockReturnValue(evidence.promise as never);
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    expect((await screen.findAllByText("Sources")).length).toBeGreaterThanOrEqual(1);
    expect(statValue("Sources")).toBe("—");
    evidence.resolve(libraryWith([run("t1", "not_started", 2)]));
    await waitFor(() => expect(statValue("Sources")).toBe("2"));
  });
});

describe("project overview Progress (fix 3c)", () => {
  it("averages the list_projects derivation: finished run 100, the rest stored", async () => {
    vi.mocked(api.tasks).mockResolvedValue([workTask, secondTask]);
    vi.mocked(api.projectEvidence).mockResolvedValue(libraryWith([
      run("t1", "complete", 10), run("t2", "not_started", 0, 0, "WP-2", "Costing"),
    ]));
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    // (100 + 40) / 2 = 70 — the stored 0 of the finished package must not drag it down.
    await waitFor(() => expect(statValue("Progress")).toBe("70%"));
  });

  it("shows '—' for Progress with no work packages", async () => {
    vi.mocked(api.tasks).mockResolvedValue([]);
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    await waitFor(() => expect(screen.getByText("No work packages yet.")).toBeInTheDocument());
    expect(statValue("Progress")).toBe("—");
  });
});

describe("work package Progress (%) field (fix 3b)", () => {
  it("shows 100 in the field after a finished run, although the stored progress is 0", async () => {
    vi.mocked(api.projectEvidence).mockResolvedValue(libraryWith([run("t1", "complete", 10)]));
    render(<V2Frame><WorkPackageOverview projectId="p1" taskId="t1" /></V2Frame>);
    await screen.findByRole("heading", { name: "Pilot" });
    const field = screen.getByLabelText("Progress (%)") as HTMLInputElement;
    await waitFor(() => expect(field.value).toBe("100"));
    expect(screen.getByText("100%")).toBeInTheDocument();
  });

  it("shows the stored progress in the field while the run has not finished", async () => {
    vi.mocked(api.tasks).mockResolvedValue([{ ...workTask, progress: 40 }]);
    vi.mocked(api.projectEvidence).mockResolvedValue(libraryWith([run("t1", "not_started", 0)]));
    render(<V2Frame><WorkPackageOverview projectId="p1" taskId="t1" /></V2Frame>);
    await screen.findByRole("heading", { name: "Pilot" });
    const field = screen.getByLabelText("Progress (%)") as HTMLInputElement;
    await waitFor(() => expect(field.value).toBe("40"));
    expect(screen.getByText("40%")).toBeInTheDocument();
  });
});
