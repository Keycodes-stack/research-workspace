import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EvidenceItem, EvidenceRun, Message } from "@/lib/types";
import { runBeforeAsk, runModels, runToAskResult } from "@/lib/v2/runTurn";

/**
 * The research run as a turn in its chat: live steps while it runs, an AnswerCard with both models and the
 * judge's statement when it completes, a retryable error when it fails, and nothing at all on a plain Ask
 * chat. The turn is derived from the server run record, so it re-renders on revisit.
 */
const projects = [{ id: "p1", name: "DNA heat study", mode: "open_discovery", meta: {} }];

const chunkMap = {
  c1: { label: "Thermal DNA melting.pdf, doi:10.1/abc", source_id: "s1", filename: null, doi: "10.1/abc",
        page_start: 3, page_end: 4, sha256: "x", text: "In buffer the strands separate above 90 C.",
        origin: "openalex", url: "https://doi.org/10.1/abc" },
  c2: { label: "GC and stability", source_id: "s2", filename: "gc.pdf", doi: null, page_start: 1, page_end: 1,
        sha256: "y", text: "GC content raises the melting point.", origin: "user_upload", url: null },
};

const items: EvidenceItem[] = [
  { id: "e1", evidence_id: "Evidence 001", task_id: "t1", work_package_code: "WP-1", work_package_title: "Pilot",
    claim_text: "Heat separates the DNA strands", quote: "strands separate above 90 C", status: "verified",
    found_by: ["model_a", "model_b"], confirmed: true, chunk_ids: ["c1"], source_id: "s1",
    source_title: "Thermal DNA melting", doi: "10.1/abc", source_url: null, origin: "openalex", pub_year: 2020,
    created_at: "2026-11-30T09:05:00Z" },
  { id: "e2", evidence_id: "Evidence 002", task_id: "t1", work_package_code: "WP-1", work_package_title: "Pilot",
    claim_text: "Melting depends on GC content", quote: "GC content raises the melting point", status: "pending",
    found_by: ["model_b"], confirmed: false, chunk_ids: ["c2"], source_id: "s2",
    source_title: "GC and stability", doi: null, source_url: null, origin: "user_upload", pub_year: null,
    created_at: "2026-11-30T09:05:00Z" },
];

const labelsOnly = { model_a: { label: "Model A" }, model_b: { label: "Model B" } };
const breakdown = {
  model_a: { label: "Model A", verified: 1, purged: 0, status: "answered", notes: null,
             claims: [{ text: "Heat separates the DNA strands", quote: "strands separate above 90 C",
                        verified: true, reason: "ok", match_kind: "exact", chunk_ids: ["c1"] }] },
  model_b: { label: "Model B", verified: 1, purged: 1, status: "answered", notes: null,
             claims: [{ text: "Melting depends on GC content", quote: "GC content raises the melting point",
                        verified: true, reason: "ok", match_kind: "exact", chunk_ids: ["c2"] }] },
};
const disagreement = {
  reason: "The models disagree on the melting point.",
  conflicts: [{
    topic: "Melting point",
    position_a: { text: "Strands separate above 90 C", conditions: null, chunk_ids: ["c1"],
                 quote: "strands separate above 90 C", verified: true, match_kind: "exact", seals: {} },
    position_b: { text: "Strands separate above 70 C", conditions: null, chunk_ids: ["c2"],
                 quote: "GC content raises the melting point", verified: true, match_kind: "exact", seals: {} },
    explanation: "Different temperatures in the two papers.", detected_by: "judge" as const,
  }],
  model_a_claims: [], model_b_claims: [],
};

const baseRun: EvidenceRun = {
  task_id: "t1", status: "complete", question: "Recover heat?", statement: "Both models agree: heat separates the strands.",
  papers_read: 9, models: labelsOnly, error: null, references_added: false,
  started_at: "2026-11-30T09:00:00Z", finished_at: "2026-11-30T09:05:00Z",
  code: "WP-1", work_package_title: "Pilot",
};
const completeRun: EvidenceRun = { ...baseRun, models: breakdown, disagreement: null, chunks: chunkMap };
const completeNoModels: EvidenceRun = { ...baseRun, models: labelsOnly, disagreement: null, chunks: {} };
const disagreeRun: EvidenceRun = { ...baseRun, models: breakdown, disagreement, chunks: chunkMap };
const queuedRun: EvidenceRun = { ...baseRun, status: "queued", statement: null, papers_read: 0, finished_at: null };
const failedRun: EvidenceRun = { ...baseRun, status: "failed", statement: null, papers_read: 0,
                                 error: "Model A is out of tokens", finished_at: "2026-11-30T09:05:00Z" };

const taskDetail = {
  id: "t1", project_id: "p1", title: "Pilot", status: "draft", mode: "open_discovery",
  source_lock_hash: null, source_ids: [],
  threads: [{ id: "chat1", title: "Pilot — research", created_at: "2026-11-30T09:00:00Z" }],
};

// Mutable server state, read by the api mock: each test sets what its chat should see.
let messagesState: Message[] = [];
let evidenceState: { run: EvidenceRun | null; items: EvidenceItem[] } = { run: null, items: [] };
let progressSteps: string[] = [];

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/projects/p1/ask/chat1",
  useRouter: () => ({ push: vi.fn() }),
  useParams: () => ({ id: "p1", chatId: "chat1" }),
}));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/image", () => ({ default: ({ alt }: { alt: string }) => <img alt={alt} /> }));
vi.mock("@/lib/api", () => ({
  api: {
    projects: vi.fn(async () => projects),
    tasks: vi.fn(async () => []),
    chats: vi.fn(async () => []),
    sources: vi.fn(async () => []),
    createChat: vi.fn(async () => ({ id: "chat1", title: "t" })),
    messages: vi.fn(async () => messagesState),
    progress: vi.fn(async () => []),
    askOpen: vi.fn(async () => { throw new Error("not asked in this test"); }),
    upload: vi.fn(async () => ({ source_id: "s9" })),
    thread: vi.fn(async () => ({ id: "chat1", task_id: "t1", project_id: "p1" })),
    task: vi.fn(async () => taskDetail),
    taskEvidence: vi.fn(async () => evidenceState),
    taskProgress: vi.fn(async () => ({ steps: progressSteps, papers_done: null, papers_total: null })),
    runTaskEvidence: vi.fn(async () => ({ task_id: "t1", status: "queued" })),
    cancelTaskEvidence: vi.fn(async () => ({ task_id: "t1", status: "failed" })),
  },
  getToken: () => "t", setToken: () => {}, consumeTokenFragment: () => {}, ApiError: class extends Error {},
}));

import V2Frame from "@/components/v2/V2Frame";
import ChatPage from "@/app/(v2)/(app)/projects/[id]/ask/[chatId]/page";
import { api } from "@/lib/api";

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  messagesState = [];
  evidenceState = { run: null, items: [] };
  progressSteps = [];
});
afterEach(() => { vi.useRealTimers(); });

const renderChat = () => render(<V2Frame><ChatPage /></V2Frame>);

describe("runToAskResult", () => {
  it("maps the run's items to claims and keeps the papers read, without a dual result", () => {
    const r = runToAskResult(completeNoModels, items);
    expect(r.kind).toBe("consensus");
    expect(r.claims.map((c) => [c.text, c.confirmed])).toEqual([
      ["Heat separates the DNA strands", true], ["Melting depends on GC content", false]]);
    expect(r.models).toBeUndefined();                                   // labels only: no model panel
    expect(r.statement).toBe("Both models agree: heat separates the strands.");
    expect(r.gate.papers_read).toBe(9);
    expect(r.verification.verified).toBe(1);
    expect(r.chunks).toEqual({});
  });

  it("keeps the dual result when the run stored one, and the disagreement when the models disagreed", () => {
    const withModels = runToAskResult(completeRun, items);
    expect(withModels.models?.model_a?.claims).toHaveLength(1);
    expect(withModels.models?.model_b?.purged).toBe(1);
    expect(withModels.disagreement).toBeNull();
    expect(withModels.chunks).toEqual(chunkMap);                        // refs come from the endpoint's map
    expect(runToAskResult(disagreeRun, items).kind).toBe("disagreement");
  });

  it("is insufficient evidence when the run finished with no items", () => {
    const r = runToAskResult({ ...completeNoModels, statement: null }, []);
    expect(r.kind).toBe("insufficient_evidence");
    expect(r.content).toBe("");
  });

  it("puts the run first only when it started before the first question", () => {
    expect(runBeforeAsk(baseRun, "2026-11-30T10:00:00Z")).toBe(true);
    expect(runBeforeAsk({ ...baseRun, started_at: "2026-11-30T11:00:00Z" }, "2026-11-30T10:00:00Z")).toBe(false);
    expect(runBeforeAsk(baseRun, null)).toBe(true);
    expect(runModels(completeNoModels)).toBeUndefined();
  });
});

describe("Chat page run turn", () => {
  it("shows a running run as the live-steps block, titled with the thread title", async () => {
    evidenceState = { run: queuedRun, items: [] };
    progressSteps = ["Searching OpenAlex and Europe PMC...", "Two models are reading 9 papers..."];
    renderChat();
    expect(await screen.findByRole("heading", { name: "Pilot — research" })).toBeInTheDocument();
    expect(await screen.findByText("Working on it…")).toBeInTheDocument();
    expect(screen.getByText("Two models are reading 9 papers...")).toBeInTheDocument();
    expect(screen.queryByRole("article")).toBeNull();                   // no answer card while running
    expect(api.taskEvidence).toHaveBeenCalledWith("t1");
    expect(api.taskProgress).toHaveBeenCalledWith("t1");
  });

  it("says Researching… when the live steps are gone mid-run, never a faked step", async () => {
    evidenceState = { run: queuedRun, items: [] };
    progressSteps = [];
    renderChat();
    expect(await screen.findByText("Working on it…")).toBeInTheDocument();
    expect(screen.getByText("Researching…")).toBeInTheDocument();
  });

  it("shows a complete run as an answer card with both models, the judge's statement and the evidence link", async () => {
    evidenceState = { run: completeRun, items };
    renderChat();
    const card = await screen.findByRole("article", { name: "Answer" });
    // Each claim appears twice in the card: once in the findings, once in its model's column.
    expect(within(card).getAllByText("Heat separates the DNA strands").length).toBe(2);
    expect(within(card).getAllByText("Melting depends on GC content").length).toBe(2);
    expect(within(card).getByText("Confirmed by both models")).toBeInTheDocument();
    expect(within(card).getByText("What each model found")).toBeInTheDocument();
    expect(within(card).getByText("Judge's statement")).toBeInTheDocument();
    expect(within(card).getByText("Both models agree: heat separates the strands.")).toBeInTheDocument();
    expect(within(card).getAllByText("[1]").length).toBeGreaterThan(0);   // citation numbers from the endpoint's chunks
    expect(screen.getByText("9 papers read · Both models agree: heat separates the strands.")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "View evidence →" });
    expect(link).toHaveAttribute("href", "/projects/p1/evidence?work_package=t1");
  });

  it("shows a complete run without a dual result: claims and statement, no model panel, no invented refs", async () => {
    evidenceState = { run: completeNoModels, items };
    renderChat();
    const card = await screen.findByRole("article", { name: "Answer" });
    expect(within(card).getByText("Heat separates the DNA strands")).toBeInTheDocument();
    expect(within(card).queryByText("What each model found")).toBeNull();
    expect(within(card).queryByText(/\[\d+\]/)).toBeNull();             // no chunks map: no citation numbers
    expect(screen.getByText("9 papers read · Both models agree: heat separates the strands.")).toBeInTheDocument();
  });

  it("shows a disagreement run with both positions", async () => {
    evidenceState = { run: disagreeRun, items };
    renderChat();
    const card = await screen.findByRole("article", { name: "The models disagree" });
    expect(within(card).getByText("Melting point")).toBeInTheDocument();
    expect(within(card).getByText(/Strands separate above 90 C/)).toBeInTheDocument();
    expect(within(card).getByText(/Strands separate above 70 C/)).toBeInTheDocument();
    expect(within(card).getByText("What each model found")).toBeInTheDocument();
  });

  it("shows a Cancel button while the run is live, and cancelling shows the cancelled error with a retry", async () => {
    evidenceState = { run: queuedRun, items: [] };
    progressSteps = ["Searching OpenAlex and Europe PMC..."];
    let finishCancel!: () => void;
    vi.mocked(api.cancelTaskEvidence).mockImplementationOnce(() => new Promise((resolve) => {
      finishCancel = () => resolve({ task_id: "t1", status: "failed" });
    }));
    renderChat();
    expect(await screen.findByText("Working on it…")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel research" }));
    expect(screen.getByRole("button", { name: "Cancelling…" })).toBeDisabled();
    evidenceState = { run: { ...failedRun, error: "The research was cancelled." }, items: [] };
    finishCancel();
    expect(await screen.findByText("The research was cancelled.")).toBeInTheDocument();
    expect(api.cancelTaskEvidence).toHaveBeenCalledWith("t1");
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
    expect(screen.queryByText("Working on it…")).toBeNull();
    expect(screen.queryByRole("button", { name: "Cancel research" })).toBeNull();
  });

  it("shows no Cancel button once the run has finished", async () => {
    evidenceState = { run: completeRun, items };
    renderChat();
    await screen.findByRole("article", { name: "Answer" });
    expect(screen.queryByRole("button", { name: "Cancel research" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Cancelling…" })).toBeNull();
  });

  it("a failed cancel keeps the live run and shows the error inline", async () => {
    evidenceState = { run: queuedRun, items: [] };
    progressSteps = ["Searching OpenAlex and Europe PMC..."];
    vi.mocked(api.cancelTaskEvidence).mockRejectedValueOnce(new Error("The research already finished."));
    renderChat();
    expect(await screen.findByText("Working on it…")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel research" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The research already finished.");
    expect(screen.getByText("Working on it…")).toBeInTheDocument();
    expect(screen.getByText("Searching OpenAlex and Europe PMC...")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel research" })).toBeInTheDocument();
  });

  it("says the run is taking longer than usual after ~10 minutes of unchanged steps", async () => {
    vi.useFakeTimers();
    evidenceState = { run: queuedRun, items: [] };
    progressSteps = ["Searching OpenAlex and Europe PMC..."];
    renderChat();
    await act(async () => { await vi.advanceTimersByTimeAsync(50); }); // flush the thread/run load
    expect(screen.getByText("Working on it…")).toBeInTheDocument();
    expect(screen.queryByText(/taking longer than usual/)).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(610_000); });
    expect(screen.getByText("This is taking longer than usual — you can cancel and retry.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel research" })).toBeInTheDocument();
    expect(screen.getByText("Working on it…")).toBeInTheDocument();   // the note never stops the polling
  });

  it("shows a failed run with a retry that restarts the research in the chat", async () => {
    evidenceState = { run: failedRun, items: [] };
    progressSteps = ["Searching OpenAlex and Europe PMC..."];
    renderChat();
    expect(await screen.findByText("Model A is out of tokens")).toBeInTheDocument();
    evidenceState = { run: queuedRun, items: [] };                      // the re-run, once Retry is pressed
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(api.runTaskEvidence).toHaveBeenCalledWith("t1");
    expect(await screen.findByText("Working on it…")).toBeInTheDocument();
    expect(screen.getByText("Searching OpenAlex and Europe PMC...")).toBeInTheDocument();
  });

  it("re-renders the run from the server on revisit, even with no messages", async () => {
    evidenceState = { run: completeRun, items };
    const first = renderChat();
    expect(await screen.findByRole("article", { name: "Answer" })).toBeInTheDocument();
    first.unmount();
    renderChat();                                                       // reopened: same server record
    expect(await screen.findByRole("article", { name: "Answer" })).toBeInTheDocument();
    expect(api.taskEvidence).toHaveBeenCalledWith("t1");
  });

  it("keeps chronological order when a question predates the run", async () => {
    messagesState = [{
      id: "u1", role: "user", content: "Earlier question", answer_kind: null, top_similarity: null,
      created_at: "2026-11-30T10:00:00Z", final: null,
    }];
    evidenceState = { run: { ...completeRun, started_at: "2026-11-30T11:00:00Z" }, items };
    renderChat();
    const card = await screen.findByRole("article", { name: "Answer" });
    const q = screen.getByText("Earlier question", { selector: "div" });
    expect(q.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("shows no run turn on a plain Ask chat", async () => {
    messagesState = [
      { id: "u1", role: "user", content: "Earlier question", answer_kind: null, top_similarity: null,
        created_at: "2026-11-30T10:00:00Z", final: null },
      { id: "a1", role: "assistant", content: "Nothing found", answer_kind: "insufficient_evidence",
        top_similarity: null, created_at: "2026-11-30T10:01:00Z", final: null },
    ];
    renderChat();
    expect(await screen.findByRole("heading", { name: "Earlier question" })).toBeInTheDocument();
    expect(screen.getByText("Earlier question", { selector: "div" })).toBeInTheDocument();
    expect(screen.getByText("Nothing found")).toBeInTheDocument();
    expect(screen.queryByText("Working on it…")).toBeNull();
    expect(screen.queryByRole("article")).toBeNull();
    expect(screen.queryByRole("link", { name: "View evidence →" })).toBeNull();
  });

  it("uses the thread title when the chat has no question yet", async () => {
    renderChat();
    expect(await screen.findByRole("heading", { name: "Pilot — research" })).toBeInTheDocument();
    expect(screen.getByText("Ask a question about this project below.")).toBeInTheDocument();
  });

  it("shows a run started while the chat is already open", async () => {
    vi.useFakeTimers();
    progressSteps = ["Searching OpenAlex and Europe PMC..."];
    renderChat();
    await act(async () => { await vi.advanceTimersByTimeAsync(50); }); // flush the thread/run load
    expect(screen.getByText("Ask a question about this project below.")).toBeInTheDocument();
    expect(screen.queryByText("Working on it…")).toBeNull();
    evidenceState = { run: queuedRun, items: [] };                     // the run starts in another tab
    await act(async () => { await vi.advanceTimersByTimeAsync(4000); });
    expect(screen.getByText("Working on it…")).toBeInTheDocument();
    expect(screen.getByText("Searching OpenAlex and Europe PMC...")).toBeInTheDocument();
    expect(api.taskEvidence).toHaveBeenCalledWith("t1");
  });
});
