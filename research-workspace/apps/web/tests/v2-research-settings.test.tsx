import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const pushMock = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/projects/new",
  useRouter: () => ({ push: pushMock, replace: vi.fn(), back: vi.fn() }),
  useParams: () => ({ id: "proj-1", chatId: "chat-1" }),
}));
vi.mock("@/lib/api", () => ({
  api: {
    projects: vi.fn(async () => []),
    project: vi.fn(),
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
    messages: vi.fn(async () => []),
  },
  getToken: () => "t", setToken: () => {}, consumeTokenFragment: () => {}, ApiError: class extends Error {},
}));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/image", () => ({ default: ({ alt }: { alt: string }) => <img alt={alt} /> }));

import V2Frame from "@/components/v2/V2Frame";
import NewProjectFlow from "@/components/v2/projects/NewProjectFlow";
import ChatPage from "@/app/(v2)/(app)/projects/[id]/ask/[chatId]/page";
import { ModelsPicker, ReasoningPicker, SourcesPicker } from "@/components/v2/knowledge/ResearchPickers";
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

const PATCH = {
  type: "Technical Feasibility",
  objective: "Decide whether solid-state batteries are viable for EVs by 2030.",
  departments: ["Research & Development"],
  lead: "Ada Lovelace",
  teams: ["Core team"],
  workstreams: [{ name: "Battery chemistries", department: "Research & Development", team: "", output: "Chemistry shortlist", owner: "Ada Lovelace", reviewer: "", start: "", due: "", dependencies: "" }],
  gates: [{ name: "Go/No-go", owner: "", approver: "Ada Lovelace", date: "", criteria: "Shortlist agreed", workstreams: ["Battery chemistries"] }],
  risks: [{ risk: "Supply delay", owner: "", severity: "Medium", response: "Dual source" }],
};

/** Drive the wizard to the setup phase with a draft that passes every creation check. */
const reachSetup = async (patch: Record<string, unknown> = PATCH) => {
  vi.mocked(api.projectIntake).mockResolvedValue({
    patch, reply: "", questions: [], done: true, model: "m",
  });
  render(<V2Frame><NewProjectFlow /></V2Frame>);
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
  vi.mocked(api.upload).mockResolvedValue({ source_id: "up-1", chunks: 3 });
  vi.mocked(api.uploadProjectAttachment).mockResolvedValue({ id: "a1", filename: "img.png", content_type: "image/png", size_bytes: 10 });
});

describe("controlled pickers", () => {
  it("ModelsPicker calls onPanelChange instead of writing the global store", async () => {
    const onPanelChange = vi.fn();
    render(<ModelsPicker panel="oss-gemini" onPanelChange={onPanelChange} />);
    fireEvent.click(screen.getByRole("button", { name: /Panel · 2 models/ }));
    fireEvent.click(screen.getByRole("radio", { name: /Gemini 3.8 Flash \+ Qwen 3.8/ }));
    expect(onPanelChange).toHaveBeenCalledWith("gemini-qwen");
    expect(window.localStorage.getItem("knowledge:v1")).toBeNull();
  });

  it("ReasoningPicker calls onReasoningChange instead of writing the global store", async () => {
    const onReasoningChange = vi.fn();
    render(<ReasoningPicker reasoning="balanced" onReasoningChange={onReasoningChange} />);
    fireEvent.click(screen.getByRole("button", { name: "Reasoning: Balanced" }));
    fireEvent.click(screen.getByRole("radio", { name: /Deep reasoning/ }));
    expect(onReasoningChange).toHaveBeenCalledWith("deep");
    expect(window.localStorage.getItem("knowledge:v1")).toBeNull();
  });

  it("SourcesPicker with repos/onReposChange reports the toggled repo list", async () => {
    const onReposChange = vi.fn();
    const repos = [
      { id: "r1", name: "Google Scholar", kind: "Scholarly" as const, active: true, lastUsed: "", records: 3, added: "" },
      { id: "r2", name: "IEEE Xplore", kind: "Scholarly" as const, active: false, lastUsed: "", records: 2, added: "" },
    ];
    render(<SourcesPicker scope="both" onScopeChange={() => {}} repos={repos} onReposChange={onReposChange} />);
    fireEvent.click(screen.getByRole("button", { name: /Sources ·/ }));
    fireEvent.click(screen.getByLabelText(/IEEE Xplore/));
    expect(onReposChange).toHaveBeenCalledWith([
      expect.objectContaining({ id: "r1", active: true }),
      expect.objectContaining({ id: "r2", active: true }),
    ]);
    expect(window.localStorage.getItem("knowledge:v1")).toBeNull();
  });

  it("uncontrolled pickers still write the global store", async () => {
    render(<ModelsPicker />);
    fireEvent.click(screen.getByRole("button", { name: /Panel · 2 models/ }));
    fireEvent.click(screen.getByRole("radio", { name: /Gemini 3.8 Flash \+ Qwen 3.8/ }));
    expect(JSON.parse(window.localStorage.getItem("knowledge:v1") ?? "{}").panel).toBe("gemini-qwen");
  });
});

describe("wizard research settings", () => {
  it("shows the pickers in the prompt phase and sends research_settings on create", async () => {
    vi.mocked(api.projectIntake).mockResolvedValue({
      patch: PATCH, reply: "", questions: [], done: true, model: "m",
    });
    render(<V2Frame><NewProjectFlow /></V2Frame>);
    // Prompt phase: the research pickers sit next to the attach buttons.
    expect(screen.getByRole("button", { name: /Sources ·/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Panel · 2 models/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reasoning: Balanced" })).toBeInTheDocument();
    // Drive to setup and create with the defaults seeded from the store.
    fireEvent.change(await screen.findByLabelText("Project idea"), { target: { value: IDEA } });
    fireEvent.click(screen.getByRole("button", { name: "Start project setup" }));
    await screen.findByLabelText("Search for sources");
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await screen.findByText("Project successfully initialized!");
    expect(api.createProjectComplete).toHaveBeenCalledWith(expect.objectContaining({
      research_settings: {
        evidence_scope: "both",
        repo_ids: ["r1", "r2", "r3", "r4", "r5"],
        panel: "oss-gemini",
        reasoning: "balanced",
      },
    }));
  });

  it("closed-repository projects seed uploads-only and disable the online search box", async () => {
    await reachSetup({ ...PATCH, mode: "closed_repository" });
    // The scope is seeded by an effect when setup opens; wait for it rather than asserting the first paint.
    await waitFor(() => expect(screen.getByLabelText("Search for sources")).toBeDisabled());
    const search = screen.getByLabelText("Search for sources");
    expect(search).toBeDisabled();
    expect(screen.getByRole("button", { name: "Search sources" })).toBeDisabled();
    expect(screen.getByText(/Online search is off for this project — uploads only/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await screen.findByText("Project successfully initialized!");
    expect(api.discoverStandalone).not.toHaveBeenCalled();
    expect(api.ingestSelected).not.toHaveBeenCalled();
    expect(api.createProjectComplete).toHaveBeenCalledWith(expect.objectContaining({
      research_settings: expect.objectContaining({ evidence_scope: "uploads" }),
    }));
  });

  it("uploaded PDF source_ids are attached to the work packages", async () => {
    vi.mocked(api.projectIntake).mockResolvedValue({
      patch: PATCH, reply: "", questions: [], done: true, model: "m",
    });
    render(<V2Frame><NewProjectFlow /></V2Frame>);
    const pdfInput = document.querySelector('input[type="file"][accept="application/pdf,.pdf"]') as HTMLInputElement;
    const pdf = new File(["%PDF-1.4"], "brief.pdf", { type: "application/pdf" });
    fireEvent.change(pdfInput, { target: { files: [pdf] } });
    expect(await screen.findByText("brief.pdf")).toBeInTheDocument();
    fireEvent.change(await screen.findByLabelText("Project idea"), { target: { value: IDEA } });
    fireEvent.click(screen.getByRole("button", { name: "Start project setup" }));
    await screen.findByLabelText("Search for sources");
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await screen.findByText("Project successfully initialized!");
    expect(api.upload).toHaveBeenCalledWith("proj-1", pdf);
    expect(api.setTaskSources).toHaveBeenCalledWith("task-1", ["up-1"]);
  });

  it("uploaded PDF ids join the ingested scholarly sources", async () => {
    vi.mocked(api.projectIntake).mockResolvedValue({
      patch: PATCH, reply: "", questions: [], done: true, model: "m",
    });
    vi.mocked(api.discoverStandalone).mockResolvedValue({ papers: [PAPER], dropped: [], stats: {}, errors: [] });
    vi.mocked(api.ingestSelected).mockResolvedValue({ sources: [{ source_id: "src-1", title: PAPER.title, doi: PAPER.doi, status: "ingested" }], skipped: [] });
    render(<V2Frame><NewProjectFlow /></V2Frame>);
    const pdfInput = document.querySelector('input[type="file"][accept="application/pdf,.pdf"]') as HTMLInputElement;
    fireEvent.change(pdfInput, { target: { files: [new File(["%PDF-1.4"], "brief.pdf", { type: "application/pdf" })] } });
    fireEvent.change(await screen.findByLabelText("Project idea"), { target: { value: IDEA } });
    fireEvent.click(screen.getByRole("button", { name: "Start project setup" }));
    await screen.findByLabelText("Search for sources");
    fireEvent.click(screen.getByRole("button", { name: "Search sources" }));
    await screen.findByText(PAPER.title);
    fireEvent.click(screen.getByLabelText(/Solid-state electrolytes for electric vehicles/));
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await screen.findByText("Project successfully initialized!");
    expect(api.setTaskSources).toHaveBeenCalledWith("task-1", ["src-1", "up-1"]);
  });
});

describe("project Ask seeding", () => {
  it("seeds scope and panel from the project's stored research_settings", async () => {
    vi.mocked(api.project).mockResolvedValue({
      id: "proj-1", name: "Solid-state Batteries", mode: "open_discovery" as const,
      research_settings: { evidence_scope: "uploads", repo_ids: ["r1"], panel: "gemini-qwen", reasoning: "deep" },
    } as never);
    render(<V2Frame><ChatPage /></V2Frame>);
    await waitFor(() => expect(api.project).toHaveBeenCalledWith("proj-1"));
    // Uploads-only scope: the Sources picker shows Uploads and no online.
    await waitFor(() => expect(screen.getByRole("button", { name: /Sources · Uploads$/ })).toBeInTheDocument());
    // Seeded panel: the Models picker still shows 2 models for the gemini-qwen panel.
    fireEvent.click(screen.getByRole("button", { name: /Panel · 2 models/ }));
    expect(screen.getByRole("radio", { name: /Gemini 3.8 Flash \+ Qwen 3.8/ })).toHaveAttribute("aria-checked", "true");
  });

  it("falls back to the browser preference when the project has no stored settings", async () => {
    vi.mocked(api.project).mockResolvedValue({
      id: "proj-1", name: "Solid-state Batteries", mode: "open_discovery" as const,
    } as never);
    render(<V2Frame><ChatPage /></V2Frame>);
    await waitFor(() => expect(api.project).toHaveBeenCalledWith("proj-1"));
    await waitFor(() => expect(screen.getByRole("button", { name: /Sources · Uploads \+ online/ })).toBeInTheDocument());
  });
});
