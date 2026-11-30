import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { EvidenceRun } from "@/lib/types";

/**
 * The percent on the Home run card: it is real only when the backend knows
 * both paper counts — while papers are being stored, done of total. While the
 * models read, the total is known but no per-paper done exists, so no percent
 * is shown rather than a faked one; likewise before retrieval picks papers,
 * or when nothing new is stored (total 0). Formula: Math.round(100 * done / total).
 */
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));

type Progress = { steps: string[]; papers_done: number | null; papers_total: number | null };
const taskProgress = vi.fn(async (tid: string): Promise<Progress> => ({
  steps: ["Reading the project and the work package..."],
  papers_done: null,
  papers_total: null,
}));
vi.mock("@/lib/api", () => ({
  api: { taskProgress: (tid: string) => taskProgress(tid) },
  getToken: () => "t", setToken: () => {}, consumeTokenFragment: () => {}, ApiError: class extends Error {},
}));

import RunStatusCard from "@/components/v2/home/RunStatusCard";

const runningRun: EvidenceRun = {
  task_id: "t1", status: "running", question: "q", statement: null, papers_read: 0,
  models: {}, error: null, references_added: false, started_at: "2026-11-28T10:00:00Z", finished_at: null,
  code: "WP-1", work_package_title: "Pilot", sources: { papers: 0, uploads: 0 },
};

const renderCard = () => render(
  <RunStatusCard projectId="p1" highlightTaskId="t1" runs={[runningRun]} loading={false} error={null} onRetry={() => {}} />,
);

beforeEach(() => {
  vi.clearAllMocks();
  taskProgress.mockImplementation(async () => ({
    steps: ["Reading the project and the work package..."],
    papers_done: null,
    papers_total: null,
  }));
});

describe("RunStatusCard percent", () => {
  it("shows a real percent while papers are being stored, done of total", async () => {
    taskProgress.mockResolvedValue({
      steps: ["Stored 4 of 10: A paper title (full text, 12 passages)"],
      papers_done: 4,
      papers_total: 10,
    });
    renderCard();
    expect(await screen.findByText("Stored 4 of 10: A paper title (full text, 12 passages)")).toBeInTheDocument();
    expect(screen.getByText(/· 40%/)).toBeInTheDocument();
    expect(taskProgress).toHaveBeenCalledWith("t1");
  });

  it("rounds the percent: 1 of 3 stored is 33%", async () => {
    taskProgress.mockResolvedValue({
      steps: ["Stored 1 of 3: A paper title (abstract, 2 passages)"],
      papers_done: 1,
      papers_total: 3,
    });
    renderCard();
    await screen.findByText(/Stored 1 of 3/);
    expect(screen.getByText(/· 33%/)).toBeInTheDocument();
  });

  it("shows no percent while the models read — total known, done is null — rather than a faked one", async () => {
    taskProgress.mockResolvedValue({
      steps: ["Two models are reading 10 papers..."],
      papers_done: null,
      papers_total: 10,
    });
    renderCard();
    expect(await screen.findByText("Two models are reading 10 papers...")).toBeInTheDocument();
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
  });

  it("shows no percent before retrieval picks papers — both counts null", async () => {
    taskProgress.mockResolvedValue({
      steps: ["Reading the project and the work package..."],
      papers_done: null,
      papers_total: null,
    });
    renderCard();
    expect(await screen.findByText("Reading the project and the work package...")).toBeInTheDocument();
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
  });

  it("shows no percent when nothing new is stored — total 0, so done/total is meaningless", async () => {
    taskProgress.mockResolvedValue({
      steps: ["Found 42 papers. Downloading and reading the top 0 new ones by relevance (full text when open access)..."],
      papers_done: 0,
      papers_total: 0,
    });
    renderCard();
    expect(await screen.findByText(/top 0 new ones/)).toBeInTheDocument();
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
  });
});
