import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { pushMock } = vi.hoisted(() => ({ pushMock: vi.fn() }));

vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/projects/p1/work-packages/t1/canvas",
  useRouter: () => ({ push: pushMock, replace: vi.fn() }),
  useParams: () => ({ id: "p1", taskId: "t1" }),
  notFound: () => { throw new Error("NEXT_NOT_FOUND"); },
}));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/image", () => ({ default: ({ alt }: { alt: string }) => <img alt={alt} /> }));

const proposal = {
  summary: "Add the battery cost finding",
  target: "findings",
  section_title: "Findings",
  proposed_text: "Battery costs fell 12% in 2026.",
  apply_mode: "append",
};

vi.mock("@/lib/api", () => ({
  api: {
    projects: vi.fn(async () => [{ id: "p1", slug: "dna-p1", name: "DNA heat study", mode: "open_discovery" }]),
    tasks: vi.fn(async () => []),
    task: vi.fn(async () => ({ id: "t1", project_id: "p1", title: "Pilot", status: "draft", mode: "open_discovery", source_lock_hash: null, source_ids: [], threads: [] })),
    canvas: vi.fn(async () => ({
      questions: [
        { id: "q1", thread_id: "th1", title: "Older question", question: "What is the cost?", answer: "Old answer.", source: "ask", created_at: "2026-11-01T10:00:00Z" },
        { id: "q2", thread_id: "th2", title: "Newer question", question: "What is the payback?", answer: "New answer.", source: "chat", created_at: "2026-11-20T10:00:00Z" },
      ],
      signals: [
        { id: "s1", category: "risk", text: "Battery supply is tightening.", status: "new", confidence: "high", models_agree: true, source_count: 3, merged_into: null, created_at: "2026-11-20T09:00:00Z" },
      ],
    })),
    scanSignals: vi.fn(async () => ({ created: 0, already_known: 1, skipped: [] })),
    signalAction: vi.fn(async () => ({ status: "dismissed" })),
    canvasRecommendations: vi.fn(async () => ({ proposals: [proposal] })),
    workPackageDocument: vi.fn(async () => ({ task_id: "t1", title: "Pilot", body: "", format: "tiptap", version: 3, updated_at: null, ai_drafted: false })),
    canvasApply: vi.fn(async () => ({ task_id: "t1", version: 4 })),
  },
  getToken: () => "t", setToken: () => {}, consumeTokenFragment: () => {}, ApiError: class extends Error {},
}));

import V2Frame from "@/components/v2/V2Frame";
import WorkPackageCanvas from "@/components/v2/projects/WorkPackageCanvas";
import { api } from "@/lib/api";

beforeEach(() => { vi.clearAllMocks(); });

function renderCanvas() {
  render(<V2Frame><WorkPackageCanvas projectId="p1" taskId="t1" /></V2Frame>);
}

async function openProposals() {
  renderCanvas();
  await screen.findByText("Newer question");
  const user = userEvent.setup();
  // First "Suggest document update" belongs to the newest question.
  await user.click(screen.getAllByRole("button", { name: "Suggest document update" })[0]);
  expect(await screen.findByText("Add the battery cost finding")).toBeInTheDocument();
  return user;
}

describe("work package canvas", () => {
  it("renders questions newest first, plus the signals", async () => {
    renderCanvas();
    const newer = await screen.findByText("Newer question");
    const older = screen.getByText("Older question");
    expect(newer.compareDocumentPosition(older) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText("New answer.")).toBeInTheDocument();
    expect(screen.getByText("Battery supply is tightening.")).toBeInTheDocument();
    expect(screen.getByText("risk")).toBeInTheDocument();
    expect(screen.getByText(/Confidence: high/)).toBeInTheDocument();
    expect(screen.queryByText("No questions yet")).toBeNull();
  });

  it("says so when there are no questions", async () => {
    vi.mocked(api.canvas).mockResolvedValueOnce({ questions: [], signals: [] });
    renderCanvas();
    expect(await screen.findByText("No questions yet")).toBeInTheDocument();
    expect(screen.getByText("No signals yet.")).toBeInTheDocument();
  });

  it("suggest-update shows a proposal card", async () => {
    await openProposals();
    expect(api.canvasRecommendations).toHaveBeenCalledWith("t1", { kind: "question", id: "q2" });
    expect(screen.getByText("Battery costs fell 12% in 2026.")).toBeInTheDocument();
    expect(screen.getByText(/Target: Findings/)).toBeInTheDocument();
  });

  it("Approve fetches a fresh version, applies, and shows the new version", async () => {
    const user = await openProposals();
    await user.click(screen.getByRole("button", { name: "Approve" }));
    await vi.waitFor(() => expect(api.workPackageDocument).toHaveBeenCalledWith("t1"));
    expect(api.canvasApply).toHaveBeenCalledWith("t1", proposal, 3);
    expect(await screen.findByText(/Saved as version 4/)).toBeInTheDocument();
    expect(screen.queryByText("Add the battery cost finding")).toBeNull();
  });

  it("Open workspace navigates to the work package workspace", async () => {
    const user = await openProposals();
    await user.click(screen.getByRole("button", { name: "Approve" }));
    expect(await screen.findByText(/Saved as version 4/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Open workspace" }));
    expect(pushMock).toHaveBeenCalledWith("/projects/p1/workspace/t1");
  });

  it("a 409 shows the stale-document message instead of applying", async () => {
    vi.mocked(api.canvasApply).mockRejectedValueOnce(Object.assign(new Error("conflict"), { status: 409 }));
    const user = await openProposals();
    await user.click(screen.getByRole("button", { name: "Approve" }));
    expect(await screen.findByText("Document changed — reload and try again")).toBeInTheDocument();
    expect(screen.queryByText(/Saved as version/)).toBeNull();
  });

  it("Dismiss removes the proposal card and writes nothing", async () => {
    const user = await openProposals();
    const card = screen.getByText("Add the battery cost finding").closest("li")!;
    await user.click(within(card).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText("Add the battery cost finding")).toBeNull();
    expect(api.canvasApply).not.toHaveBeenCalled();
    expect(api.workPackageDocument).not.toHaveBeenCalled();
  });
});
