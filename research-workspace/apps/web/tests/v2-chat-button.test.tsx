import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DecisionGate, Message, TaskRow } from "@/lib/types";

/**
 * The Chat button next to Run / Run again / Start research opens the work package's research
 * chat WITHOUT starting a run: it reuses the work package's existing thread, or creates the empty
 * one ("<work package title> — research") — the same thread Run again uses, so Chat and Run always
 * land in the same chat and a run started from there shows in it. It never calls runTaskEvidence.
 *
 * From that chat, an "Open canvas →" link shifts to the work package's canvas. A plain project
 * chat has no work package — its thread hangs off the project's hidden chat task, which the project
 * task list never contains (research tasks only) — so the link must not render there.
 */
const push = vi.fn();
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/projects/p1",
  useRouter: () => ({ push, replace: vi.fn() }),
  useParams: () => ({ id: "p1", chatId: "chat1" }),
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
// A plain project chat's thread hangs off the hidden chat task, not a work package.
const chatTaskDetail = {
  id: "tc", project_id: "p1", title: "Halden chat", status: "draft", mode: "open_discovery",
  source_lock_hash: null, source_ids: [],
  threads: [{ id: "chat1", title: "New chat", created_at: "2026-11-30T10:00:00Z" }],
};

// Mutable server state, read by the api mock: each test sets what its page should see.
let tasksState: TaskRow[] = [workTask];
let messagesState: Message[] = [];
let threadState = { id: "chat1", task_id: "t1", project_id: "p1" };
let taskDetailState: typeof taskWithThread = taskWithThread;
let evidenceState: { run: unknown; items: unknown[] } = { run: null, items: [] };

vi.mock("@/lib/api", () => ({
  api: {
    projects: vi.fn(async () => [project]),
    tasks: vi.fn(async () => tasksState),
    sources: vi.fn(async () => []),
    signals: vi.fn(async () => []),
    projectEvidence: vi.fn(async () => ({ summary: {}, models: {}, runs: [evidenceRun], items: [] })),
    projectGates: vi.fn(async () => [gate]),
    setGateStatus: vi.fn(async () => ({ id: "g1", gate_name: "Gate 1", status: "Approved", decided_at: null })),
    updateWorkPackage: vi.fn(async () => ({ code: "WP-1", lead_id: "Sara", due_date: null, stage: "Validation", progress: 100 })),
    createWorkPackage: vi.fn(async () => ({ id: "t9", code: "WP-3", title: "Battery tests" })),
    runTaskEvidence: vi.fn(async () => ({ task_id: "t1", status: "queued" })),
    task: vi.fn(async () => taskDetailState),
    createThread: vi.fn(async () => ({ id: "th-new" })),
    thread: vi.fn(async () => threadState),
    taskEvidence: vi.fn(async () => evidenceState),
    taskProgress: vi.fn(async () => ({ steps: [], papers_done: null, papers_total: null })),
    cancelTaskEvidence: vi.fn(async () => ({ task_id: "t1", status: "failed" })),
    messages: vi.fn(async () => messagesState),
    chats: vi.fn(async () => []),
    createChat: vi.fn(async () => ({ id: "chat1", title: "t" })),
    askOpen: vi.fn(async () => { throw new Error("not asked in this test"); }),
    upload: vi.fn(async () => ({ source_id: "s9" })),
  },
  getToken: () => "t", setToken: () => {}, consumeTokenFragment: () => {}, ApiError: class extends Error {}, httpStatusOf: (e: unknown) => (e && typeof e === "object" && "status" in e && typeof (e as { status: unknown }).status === "number" ? (e as { status: number }).status : null),
}));

import V2Frame from "@/components/v2/V2Frame";
import ProjectOverview from "@/components/v2/projects/ProjectOverview";
import WorkPackageOverview from "@/components/v2/projects/WorkPackageOverview";
import ChatPage from "@/app/(v2)/(app)/projects/[id]/ask/[chatId]/page";
import { api } from "@/lib/api";

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  tasksState = [workTask];
  messagesState = [];
  threadState = { id: "chat1", task_id: "t1", project_id: "p1" };
  taskDetailState = taskWithThread;
  evidenceState = { run: null, items: [] };
});

describe("Chat button opens the research chat without starting a run", () => {
  it("Work Package Overview: Chat opens the existing research chat and starts no run", async () => {
    render(<V2Frame><WorkPackageOverview projectId="p1" taskId="t1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Chat" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/projects/p1/ask/th-old"));
    expect(api.runTaskEvidence).not.toHaveBeenCalled();
    expect(api.createThread).not.toHaveBeenCalled();
  });

  it("Work Package Overview: no thread yet, so Chat creates the empty one and starts no run", async () => {
    vi.mocked(api.task).mockResolvedValueOnce(taskWithoutThread as never);
    render(<V2Frame><WorkPackageOverview projectId="p1" taskId="t1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Chat" }));
    await waitFor(() => expect(api.createThread).toHaveBeenCalledWith("t1", "Pilot — research"));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/projects/p1/ask/th-new"));
    expect(api.runTaskEvidence).not.toHaveBeenCalled();
  });

  it("Work Package Overview: a failed thread lookup starts no run and shows the error", async () => {
    vi.mocked(api.task).mockRejectedValueOnce(new Error("Could not load the work package."));
    render(<V2Frame><WorkPackageOverview projectId="p1" taskId="t1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Chat" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the work package.");
    expect(api.runTaskEvidence).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    expect(api.createThread).not.toHaveBeenCalled();
  });

  it("Project Overview: Chat opens the existing research chat and starts no run", async () => {
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Chat" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/projects/p1/ask/th-old"));
    expect(api.runTaskEvidence).not.toHaveBeenCalled();
    expect(api.createThread).not.toHaveBeenCalled();
  });

  it("Project Overview: no thread yet, so Chat creates the empty one and starts no run", async () => {
    vi.mocked(api.task).mockResolvedValueOnce(taskWithoutThread as never);
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    fireEvent.click(await screen.findByRole("button", { name: "Chat" }));
    await waitFor(() => expect(api.createThread).toHaveBeenCalledWith("t1", "Pilot — research"));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/projects/p1/ask/th-new"));
    expect(api.runTaskEvidence).not.toHaveBeenCalled();
  });
});

describe("Chat page canvas link", () => {
  it("a work package's chat links to that work package's canvas", async () => {
    render(<V2Frame><ChatPage /></V2Frame>);
    const link = await screen.findByRole("link", { name: "Open canvas →" });
    expect(link).toHaveAttribute("href", "/projects/p1/work-packages/t1/canvas");
  });

  it("a plain project chat shows no canvas link", async () => {
    threadState = { id: "chat1", task_id: "tc", project_id: "p1" };
    taskDetailState = chatTaskDetail;
    render(<V2Frame><ChatPage /></V2Frame>);
    // The chat itself loads (its empty state), but nothing points at a canvas — in particular
    // not at the hidden chat task's canvas.
    await screen.findByText("Ask a question about this project below.");
    expect(screen.queryByRole("link", { name: /canvas/i })).toBeNull();
    expect(document.querySelector('a[href*="/canvas"]')).toBeNull();
  });
});
