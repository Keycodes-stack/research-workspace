import { fireEvent, render, screen } from "@testing-library/react";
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
import { api } from "@/lib/api";
import { updateKnowledge } from "@/lib/v2/design/knowledge";

const IDEA = "Solid-state batteries for electric vehicles by 2030";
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

/** A Knowledge Library entry added by the user, with the timestamp id KnowledgeLibrary.addRepos assigns. */
const TIMESTAMP_ID = `r${Date.now()}0`;
const repo = (id: string, name: string, kind: "Scholarly" | "News" | "Upload", active: boolean) =>
  ({ id, name, kind, active, lastUsed: "", records: 1, added: "" });
/** Store with a user-added timestamp repo (active) alongside the known r1..r5 (active) and r6..r8 (inactive). */
const seedStoreWithUserRepo = () => {
  updateKnowledge(() => ({
    repos: [
      repo(TIMESTAMP_ID, "My Upload", "Upload", true),
      ...["r1", "r2", "r3", "r4", "r5"].map((id) => repo(id, id, "Scholarly", true)),
      ...["r6", "r7", "r8"].map((id) => repo(id, id, "News", false)),
    ],
  }));
};

/** Drive the wizard to the setup phase with a draft that passes every creation check. */
const reachSetup = async () => {
  render(<V2Frame><NewProjectFlow /></V2Frame>);
  fireEvent.change(await screen.findByLabelText("Project idea"), { target: { value: IDEA } });
  fireEvent.click(screen.getByRole("button", { name: "Start project setup" }));
  await screen.findByLabelText("Search for sources");
};

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  vi.mocked(api.projectIntake).mockResolvedValue({ patch: PATCH, reply: "", questions: [], done: true, model: "m" });
  vi.mocked(api.projectInsights).mockResolvedValue({
    summary: "Viable.", recommendation: "Pilot first.", feasibility: 72,
    stats: [], risks: [], questions: [], nextSteps: [], model: "m", generatedAt: "2026-11-22T00:00:00Z",
  });
  vi.mocked(api.createProjectComplete).mockResolvedValue(CREATED as never);
  vi.mocked(api.setTaskSources).mockResolvedValue({ source_ids: ["src-1"] });
  vi.mocked(api.upload).mockResolvedValue({ source_id: "up-1", chunks: 3 });
  vi.mocked(api.uploadProjectAttachment).mockResolvedValue({ id: "a1", filename: "img.png", content_type: "image/png", size_bytes: 10 });
});

describe("wizard repo_ids", () => {
  it("seeds repo_ids from the store without user-added timestamp repos", async () => {
    seedStoreWithUserRepo();
    await reachSetup();
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await screen.findByText("Project successfully initialized!");
    expect(api.createProjectComplete).toHaveBeenCalledWith(expect.objectContaining({
      research_settings: expect.objectContaining({ repo_ids: ["r1", "r2", "r3", "r4", "r5"] }),
    }));
    // The user-added repo stays in the Knowledge Library store; only the send is filtered.
    const stored = JSON.parse(window.localStorage.getItem("knowledge:v1") ?? "{}").repos.map((r: { id: string }) => r.id) as string[];
    expect(stored).toContain(TIMESTAMP_ID);
  });

  it("still sends only known ids when an unknown id is toggled on in state", async () => {
    seedStoreWithUserRepo();
    render(<V2Frame><NewProjectFlow /></V2Frame>);
    // Toggle the user-added repo on in the prompt-phase Sources picker: the state now holds
    // its timestamp id, so only the send-time backstop can keep it out of the request.
    fireEvent.click(screen.getByRole("button", { name: /Sources ·/ }));
    fireEvent.click(screen.getByLabelText(/My Upload/));
    fireEvent.change(await screen.findByLabelText("Project idea"), { target: { value: IDEA } });
    fireEvent.click(screen.getByRole("button", { name: "Start project setup" }));
    await screen.findByLabelText("Search for sources");
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await screen.findByText("Project successfully initialized!");
    expect(api.createProjectComplete).toHaveBeenCalledWith(expect.objectContaining({
      research_settings: expect.objectContaining({ repo_ids: ["r1", "r2", "r3", "r4", "r5"] }),
    }));
  });
});
