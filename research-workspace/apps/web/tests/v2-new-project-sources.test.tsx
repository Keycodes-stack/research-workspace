import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const pushMock = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/projects/new",
  useRouter: () => ({ push: pushMock, replace: vi.fn(), back: vi.fn() }),
}));
vi.mock("@/lib/api", () => ({
  api: {
    projects: vi.fn(async () => []),
    tasks: vi.fn(async () => []),
    projectIntake: vi.fn(),
    projectInsights: vi.fn(),
    saveProjectInsights: vi.fn(async () => ({ ok: true })),
    createProjectComplete: vi.fn(),
    people: vi.fn(async () => []),
    createPerson: vi.fn(),
    discoverStandalone: vi.fn(),
    ingestSelected: vi.fn(),
    setTaskSources: vi.fn(),
    upload: vi.fn(),
    uploadProjectAttachment: vi.fn(),
  },
  getToken: () => "t", setToken: () => {}, consumeTokenFragment: () => {}, ApiError: class extends Error {},
}));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/image", () => ({ default: ({ alt }: { alt: string }) => <img alt={alt} /> }));

import V2Frame from "@/components/v2/V2Frame";
import NewProjectFlow from "@/components/v2/projects/NewProjectFlow";
import { api } from "@/lib/api";
import type { DiscoveredPaper } from "@/lib/types";

const IDEA = "Solid-state batteries for electric vehicles by 2030";
const PAPER: DiscoveredPaper = {
  title: "Solid-state electrolytes for electric vehicles", doi: "10.1000/abc", authors: ["A. Researcher"],
  venue: "Nature Energy", year: 2024, cited_by_count: 12, abstract: null, source_url: null, pdf_url: null, origin: "openalex",
};
const CREATED = {
  id: "proj-1", slug: "solid-state-batteries", name: "Solid-state Batteries", mode: "open_discovery" as const,
  meta: {}, work_packages: [{ id: "task-1", wp_id: "wp-1", title: "Battery chemistries" }],
};

const renderFlow = () => render(<V2Frame><NewProjectFlow /></V2Frame>);

/** Drive the wizard to the setup phase with a draft that passes every creation check. */
const reachSetup = async () => {
  vi.mocked(api.projectIntake).mockResolvedValue({
    patch: {
      type: "Technical Feasibility",
      objective: "Decide whether solid-state batteries are viable for EVs by 2030.",
      departments: ["Research & Development"],
      lead: "Ada Lovelace",
      teams: ["Core team"],
      workstreams: [{ name: "Battery chemistries", department: "Research & Development", team: "", output: "Chemistry shortlist", owner: "Ada Lovelace", reviewer: "", start: "", due: "", dependencies: "" }],
      gates: [{ name: "Go/No-go", owner: "", approver: "Ada Lovelace", date: "", criteria: "Shortlist agreed", workstreams: ["Battery chemistries"] }],
      risks: [{ risk: "Supply delay", owner: "", severity: "Medium", response: "Dual source" }],
    },
    reply: "", questions: [], done: true, model: "m",
  });
  renderFlow();
  fireEvent.change(await screen.findByLabelText("Project idea"), { target: { value: IDEA } });
  fireEvent.click(screen.getByRole("button", { name: "Start project setup" }));
  await screen.findByLabelText("Search for sources");
};

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  vi.mocked(api.projectInsights).mockResolvedValue({
    summary: "Viable.", recommendation: "Pilot first.", feasibility: 72,
    stats: [], risks: [], questions: [], nextSteps: [], model: "m", generatedAt: "2026-11-22T00:00:00Z",
  });
  vi.mocked(api.createProjectComplete).mockResolvedValue(CREATED as never);
  vi.mocked(api.setTaskSources).mockResolvedValue({ source_ids: ["src-1"] });
});

describe("Sources step in the new-project wizard", () => {
  it("renders as the last setup step with the charter objective prefilled", async () => {
    await reachSetup();
    expect(screen.getByRole("heading", { name: /Sources/ })).toBeInTheDocument();
    // The prefill lands via an effect when setup opens, so wait for it rather than asserting the first paint.
    await waitFor(() => expect(screen.getByLabelText("Search for sources")).toHaveValue("Decide whether solid-state batteries are viable for EVs by 2030."));
    expect(screen.getByRole("button", { name: "Skip — no sources yet" })).toBeInTheDocument();
  });

  it("searches, selects a paper and attaches it to the work package on create", async () => {
    await reachSetup();
    vi.mocked(api.discoverStandalone).mockResolvedValue({ papers: [PAPER], dropped: [], stats: {}, errors: [] });
    vi.mocked(api.ingestSelected).mockResolvedValue({ sources: [{ source_id: "src-1", title: PAPER.title, doi: PAPER.doi, status: "ingested" }], skipped: [] });
    fireEvent.click(screen.getByRole("button", { name: "Search sources" }));
    await screen.findByText(PAPER.title);
    expect(api.discoverStandalone).toHaveBeenCalledWith("Decide whether solid-state batteries are viable for EVs by 2030.", { top_n: 8 });
    fireEvent.click(screen.getByLabelText(/Solid-state electrolytes for electric vehicles/));
    expect(screen.getByText("1 source selected")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await screen.findByText("Project successfully initialized!");
    expect(api.ingestSelected).toHaveBeenCalledWith("proj-1", [PAPER]);
    expect(api.setTaskSources).toHaveBeenCalledWith("task-1", ["src-1"]);
    expect(screen.queryByText(/Sources could not be attached/)).toBeNull();
    await waitFor(() => expect(pushMock).toHaveBeenCalled(), { timeout: 3000 });
  });

  it("skip creates the project without calling the source endpoints", async () => {
    await reachSetup();
    fireEvent.click(screen.getByRole("button", { name: "Skip — no sources yet" }));
    expect(screen.getByText(/Skipped — no sources will be attached/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await screen.findByText("Project successfully initialized!");
    expect(api.discoverStandalone).not.toHaveBeenCalled();
    expect(api.ingestSelected).not.toHaveBeenCalled();
    expect(api.setTaskSources).not.toHaveBeenCalled();
    await waitFor(() => expect(pushMock).toHaveBeenCalled(), { timeout: 3000 });
  });

  it("a failed attach shows the warning and still creates and redirects", async () => {
    await reachSetup();
    vi.mocked(api.discoverStandalone).mockResolvedValue({ papers: [PAPER], dropped: [], stats: {}, errors: [] });
    vi.mocked(api.ingestSelected).mockRejectedValue(new Error("ingest down"));
    fireEvent.click(screen.getByRole("button", { name: "Search sources" }));
    await screen.findByText(PAPER.title);
    fireEvent.click(screen.getByLabelText(/Solid-state electrolytes for electric vehicles/));
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await screen.findByText("Project successfully initialized!");
    expect(screen.getByRole("alert")).toHaveTextContent("Sources could not be attached — add them later from the work package");
    await waitFor(() => expect(pushMock).toHaveBeenCalled(), { timeout: 3000 });
  });
});
