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

const IDEA = "Solid-state batteries for electric vehicles by 2030";
const CREATED = {
  id: "proj-1", slug: "solid-state-batteries", name: "Solid-state Batteries", mode: "open_discovery" as const,
  meta: {}, work_packages: [{ id: "task-1", wp_id: "wp-1", title: "Battery chemistries" }],
};
/** The AI's draft, with the mode the assistant chose: closed repository. The wizard must
 *  ignore that — closed mode is gone — and create with open discovery. */
const PATCH = {
  mode: "closed_repository" as const,
  type: "Technical Feasibility",
  objective: "Decide whether solid-state batteries are viable for EVs by 2030.",
  departments: ["Research & Development"],
  lead: "Ada Lovelace",
  teams: ["Core team"],
  workstreams: [{ name: "Battery chemistries", department: "Research & Development", team: "", output: "Chemistry shortlist", owner: "Ada Lovelace", reviewer: "", start: "", due: "", dependencies: "" }],
  gates: [{ name: "Go/No-go", owner: "", approver: "Ada Lovelace", date: "", criteria: "Shortlist agreed", workstreams: ["Battery chemistries"] }],
  risks: [{ risk: "Supply delay", owner: "", severity: "Medium", response: "Dual source" }],
};

/** Drive the wizard to the setup phase with the AI's draft (mode closed). */
const reachSetup = async (patch: Record<string, unknown> = PATCH) => {
  vi.mocked(api.projectIntake).mockResolvedValue({ patch, reply: "", questions: [], done: true, model: "m" });
  render(<V2Frame><NewProjectFlow /></V2Frame>);
  fireEvent.change(await screen.findByLabelText("Project idea"), { target: { value: IDEA } });
  fireEvent.click(screen.getByRole("button", { name: "Start project setup" }));
  await screen.findByLabelText("Search for sources");
};
/** Open a setup section via its card's Edit Details button (in section order:
    Charter, Organization, Delivery, Controls, Review, Sources). The stepper
    numbers turn into checkmarks once a section is passed, so they are not stable. */
const editSection = (i: number) =>
  fireEvent.click(screen.getAllByRole("button", { name: "Edit Details" })[i]);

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

describe("wizard research mode", () => {
  it("shows open discovery as fixed text, never a mode select, and creates with open_discovery", async () => {
    await reachSetup();
    editSection(2);
    expect(await screen.findByText("Open discovery · searches scholarly sources")).toBeTruthy();
    expect(screen.queryByRole("combobox", { name: "Research mode" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await screen.findByText("Project successfully initialized!");
    expect(api.createProjectComplete).toHaveBeenCalledWith(expect.objectContaining({ mode: "open_discovery" }));
  });

  it("a closed mode in the AI patch never forces uploads-only scope", async () => {
    await reachSetup();
    // The AI chose closed, but the scope stays "both" and the online search stays on.
    editSection(5);
    expect(screen.getByLabelText("Search for sources")).not.toBeDisabled();
    expect(screen.queryByText(/Online search is off for this project/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await screen.findByText("Project successfully initialized!");
    expect(api.createProjectComplete).toHaveBeenCalledWith(expect.objectContaining({
      mode: "open_discovery",
      research_settings: expect.objectContaining({ evidence_scope: "both" }),
    }));
  });

  it("a human date from the AI patch is shown as an ISO date and the project is created", async () => {
    await reachSetup({ ...PATCH, start: "8 December 2026", target: "30 June 2027" });
    editSection(0);
    const target = (await screen.findByLabelText("Target completion")) as HTMLInputElement;
    expect(target.value).toBe("2027-06-30");
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await screen.findByText("Project successfully initialized!");
    expect(api.createProjectComplete).toHaveBeenCalledWith(expect.objectContaining({
      charter: expect.objectContaining({ start: "2026-12-08", target: "2027-06-30" }),
    }));
  });
});
