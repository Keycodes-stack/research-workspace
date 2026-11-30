import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DecisionGate, TaskRow } from "@/lib/types";

/**
 * Run / Run again / Start research / Retry on the Project Overview always opens
 * the work package's research chat: the thread is found or created FIRST, and only
 * then does the run start on the server — a run with no thread is invisible in the
 * UI. The task's most recent thread is reused, or one is created for this run
 * ("<work package title> — research"). A failed thread lookup or creation starts no
 * run; a failed start stays on the page and shows the error instead; a 409 (already
 * running) still opens the run's chat.
 */
const push = vi.fn();
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/projects/p1",
  useRouter: () => ({ push, replace: vi.fn() }),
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
  brief: JSON.stringify({
    objective: "Recover heat", approach: "Field test",
    workstream: { owner: "Sara", reviewer: "Ali", department: "Engineering", team: "Heat team", output: "Pilot report", start: "2027-01-10", due: "2027-03-01", dependencies: "Baseline" },
  }),
  code: "WP-1", lead_id: "Sara", due_date: "2027-03-01", stage: "Discovery", progress: 20, depends_on: ["Baseline"],
};
const gate: DecisionGate = {
  id: "g1", gate_name: "Gate 1", target_date: "2027-03-15", decision_owner: "Sara", approver: "Director",
  acceptance_criteria: "Payback under 3 years", gate_scope: "Pilot", status: "Pending", decided_at: null,
};
const evidenceRun = {
  task_id: "t1", status: "complete", question: "q", statement: null, papers_read: 10,
  models: {}, error: null, references_added: false, started_at: "", finished_at: "",
  code: "WP-1", work_package_title: "Pilot", sources: { papers: 12, uploads: 0 },
};
const taskWithThread = {
  id: "t1", project_id: "p1", title: "Pilot", status: "draft", mode: "open_discovery",
  source_lock_hash: null, source_ids: [],
  threads: [{ id: "th-old", title: "Pilot — research", created_at: "2026-11-30T10:00:00Z" }],
};
const taskWithoutThread = { ...taskWithThread, threads: [] };

vi.mock("@/lib/api", () => ({
  api: {
    projects: vi.fn(async () => [project]),
    tasks: vi.fn(async () => [workTask]),
    sources: vi.fn(async () => []),
    signals: vi.fn(async () => []),
    projectEvidence: vi.fn(async () => ({ summary: {}, models: {}, runs: [evidenceRun], items: [] })),
    projectGates: vi.fn(async () => [gate]),
    setGateStatus: vi.fn(async () => ({ id: "g1", gate_name: "Gate 1", status: "Approved", decided_at: null })),
    updateWorkPackage: vi.fn(async () => ({ code: "WP-1", lead_id: "Sara", due_date: null, stage: "Validation", progress: 100 })),
    createWorkPackage: vi.fn(async () => ({ id: "t9", code: "WP-3", title: "Battery tests" })),
    runTaskEvidence: vi.fn(async () => ({ task_id: "t1", status: "queued" })),
    task: vi.fn(async () => taskWithThread),
    createThread: vi.fn(async () => ({ id: "th-new" })),
  },
  getToken: () => "t", setToken: () => {}, consumeTokenFragment: () => {}, ApiError: class extends Error {}, httpStatusOf: (e: unknown) => (e && typeof e === "object" && "status" in e && typeof (e as { status: unknown }).status === "number" ? (e as { status: number }).status : null),
}));

import V2Frame from "@/components/v2/V2Frame";
import ProjectOverview from "@/components/v2/projects/ProjectOverview";
import WorkPackageOverview from "@/components/v2/projects/WorkPackageOverview";
import { api } from "@/lib/api";

beforeEach(() => { vi.clearAllMocks(); });

describe("Run opens the work package's research chat", () => {
  it("Project Overview: Run again starts the run, then opens the existing research chat", async () => {
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Run again" }));
    await waitFor(() => expect(api.runTaskEvidence).toHaveBeenCalledWith("t1"));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/projects/p1/ask/th-old"));
    expect(api.createThread).not.toHaveBeenCalled();
  });

  it("Project Overview: no thread yet, so one is created with the work package title, before the run starts", async () => {
    vi.mocked(api.task).mockResolvedValueOnce(taskWithoutThread as never);
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Run again" }));
    await waitFor(() => expect(api.runTaskEvidence).toHaveBeenCalledWith("t1"));
    await waitFor(() => expect(api.createThread).toHaveBeenCalledWith("t1", "Pilot — research"));
    // The thread is created before the run starts: no orphaned run if the click is interrupted.
    expect(vi.mocked(api.task).mock.invocationCallOrder[0]).toBeLessThan(vi.mocked(api.createThread).mock.invocationCallOrder[0]);
    expect(vi.mocked(api.createThread).mock.invocationCallOrder[0]).toBeLessThan(vi.mocked(api.runTaskEvidence).mock.invocationCallOrder[0]);
    expect(push).toHaveBeenCalledWith("/projects/p1/ask/th-new");
  });

  it("Project Overview: a failed start stays on the page and shows the error", async () => {
    vi.mocked(api.runTaskEvidence).mockRejectedValueOnce(new Error("The models are busy."));
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Run again" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The models are busy.");
    expect(api.task).toHaveBeenCalledWith("t1");       // the thread was found first, then the run failed
    expect(api.runTaskEvidence).toHaveBeenCalledWith("t1");
    expect(push).not.toHaveBeenCalled();
    expect(api.createThread).not.toHaveBeenCalled();
  });

  it("Project Overview: a failed thread lookup starts no run and shows the error", async () => {
    vi.mocked(api.task).mockRejectedValueOnce(new Error("Could not load the work package."));
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Run again" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the work package.");
    expect(api.runTaskEvidence).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    expect(api.createThread).not.toHaveBeenCalled();
  });

  it("Project Overview: a failed thread creation starts no run and shows the error", async () => {
    vi.mocked(api.task).mockResolvedValueOnce(taskWithoutThread as never);
    vi.mocked(api.createThread).mockRejectedValueOnce(new Error("Could not create the chat."));
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Run again" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not create the chat.");
    expect(api.runTaskEvidence).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
  });

  it("Project Overview: a 409 from the run start still opens the run's chat", async () => {
    vi.mocked(api.runTaskEvidence).mockRejectedValueOnce(
      Object.assign(new Error("This work package is already being researched."), { status: 409 }));
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Run again" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/projects/p1/ask/th-old"));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("Work Package Overview run opens the research chat", () => {
  it("Work Package Overview: Run again starts the run, then opens the existing research chat", async () => {
    render(<V2Frame><WorkPackageOverview projectId="p1" taskId="t1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Run again" }));
    await waitFor(() => expect(api.runTaskEvidence).toHaveBeenCalledWith("t1"));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/projects/p1/ask/th-old"));
    expect(api.createThread).not.toHaveBeenCalled();
  });

  it("Work Package Overview: no thread yet, so one is created with the work package title, before the run starts", async () => {
    vi.mocked(api.task).mockResolvedValueOnce(taskWithoutThread as never);
    render(<V2Frame><WorkPackageOverview projectId="p1" taskId="t1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Run again" }));
    await waitFor(() => expect(api.runTaskEvidence).toHaveBeenCalledWith("t1"));
    await waitFor(() => expect(api.createThread).toHaveBeenCalledWith("t1", "Pilot — research"));
    expect(vi.mocked(api.task).mock.invocationCallOrder[0]).toBeLessThan(vi.mocked(api.createThread).mock.invocationCallOrder[0]);
    expect(vi.mocked(api.createThread).mock.invocationCallOrder[0]).toBeLessThan(vi.mocked(api.runTaskEvidence).mock.invocationCallOrder[0]);
    expect(push).toHaveBeenCalledWith("/projects/p1/ask/th-new");
  });

  it("Work Package Overview: a failed start stays on the page and shows the error", async () => {
    vi.mocked(api.runTaskEvidence).mockRejectedValueOnce(new Error("The models are busy."));
    render(<V2Frame><WorkPackageOverview projectId="p1" taskId="t1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Run again" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The models are busy.");
    expect(api.task).toHaveBeenCalledWith("t1");       // the thread was found first, then the run failed
    expect(api.runTaskEvidence).toHaveBeenCalledWith("t1");
    expect(push).not.toHaveBeenCalled();
    expect(api.createThread).not.toHaveBeenCalled();
  });

  it("Work Package Overview: a failed thread lookup starts no run and shows the error", async () => {
    vi.mocked(api.task).mockRejectedValueOnce(new Error("Could not load the work package."));
    render(<V2Frame><WorkPackageOverview projectId="p1" taskId="t1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Run again" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the work package.");
    expect(api.runTaskEvidence).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    expect(api.createThread).not.toHaveBeenCalled();
  });

  it("Work Package Overview: a 409 from the run start still opens the run's chat", async () => {
    vi.mocked(api.runTaskEvidence).mockRejectedValueOnce(
      Object.assign(new Error("This work package is already being researched."), { status: 409 }));
    render(<V2Frame><WorkPackageOverview projectId="p1" taskId="t1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Run again" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/projects/p1/ask/th-old"));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
