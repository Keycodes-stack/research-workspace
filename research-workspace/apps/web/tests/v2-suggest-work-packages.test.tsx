import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DecisionGate, TaskRow } from "@/lib/types";

/**
 * "Suggest with AI" next to "+ New work package" asks the server for work package
 * suggestions and lists them (title + brief). Each Add creates that work package with
 * the same api.createWorkPackage the form uses, then reloads the table in place —
 * no navigation. Empty suggestions show the server's reply; a failed call shows an
 * inline error and the page keeps working.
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
const suggestions = [
  { title: "Battery tests", brief: "Compare cells" },
  { title: "Heat recovery", brief: "Measure the exchanger" },
];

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
    suggestWorkPackages: vi.fn(async () => ({ suggestions, reply: "Two suggestions.", model: "test-model" })),
    runTaskEvidence: vi.fn(async () => ({ task_id: "t1", status: "queued" })),
  },
  getToken: () => "t", setToken: () => {}, consumeTokenFragment: () => {}, ApiError: class extends Error {}, httpStatusOf: (e: unknown) => (e && typeof e === "object" && "status" in e && typeof (e as { status: unknown }).status === "number" ? (e as { status: number }).status : null),
}));

import V2Frame from "@/components/v2/V2Frame";
import ProjectOverview from "@/components/v2/projects/ProjectOverview";
import { api } from "@/lib/api";

beforeEach(() => { vi.clearAllMocks(); });

describe("Suggest work packages with AI", () => {
  it("lists the suggestions and Add creates one and reloads the table in place", async () => {
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    await screen.findByRole("heading", { name: "Work Packages" });
    const tasksBefore = vi.mocked(api.tasks).mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Suggest with AI" }));
    expect(await screen.findByText("Battery tests")).toBeInTheDocument();
    expect(screen.getByText("Compare cells")).toBeInTheDocument();
    expect(screen.getByText("Heat recovery")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Add Battery tests" }));
    await waitFor(() => expect(api.createWorkPackage).toHaveBeenCalledWith("p1", { title: "Battery tests", brief: "Compare cells" }));
    await waitFor(() => expect(vi.mocked(api.tasks).mock.calls.length).toBeGreaterThan(tasksBefore));
    expect(screen.queryByText("Compare cells")).not.toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });

  it("Add all creates every suggestion and reloads the table", async () => {
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    await screen.findByRole("heading", { name: "Work Packages" });
    fireEvent.click(screen.getByRole("button", { name: "Suggest with AI" }));
    await screen.findByText("Battery tests");
    fireEvent.click(screen.getByRole("button", { name: "Add all" }));
    await waitFor(() => expect(api.createWorkPackage).toHaveBeenCalledTimes(2));
    expect(api.createWorkPackage).toHaveBeenCalledWith("p1", { title: "Battery tests", brief: "Compare cells" });
    expect(api.createWorkPackage).toHaveBeenCalledWith("p1", { title: "Heat recovery", brief: "Measure the exchanger" });
    expect(screen.queryByText("Battery tests")).not.toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });

  it("shows the server reply when there are no suggestions", async () => {
    vi.mocked(api.suggestWorkPackages).mockResolvedValueOnce({ suggestions: [], reply: "Nothing to suggest yet.", model: "test-model" });
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    await screen.findByRole("heading", { name: "Work Packages" });
    fireEvent.click(screen.getByRole("button", { name: "Suggest with AI" }));
    expect(await screen.findByText("Nothing to suggest yet.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add all" })).not.toBeInTheDocument();
    expect(api.createWorkPackage).not.toHaveBeenCalled();
  });

  it("shows an inline error and stays on the page when suggesting fails", async () => {
    vi.mocked(api.suggestWorkPackages).mockRejectedValueOnce(new Error("The models are busy."));
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    await screen.findByRole("heading", { name: "Work Packages" });
    fireEvent.click(screen.getByRole("button", { name: "Suggest with AI" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The models are busy.");
    expect(screen.queryByText("Battery tests")).not.toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });

  it("shows an inline error and stays on the page when adding a suggestion fails", async () => {
    vi.mocked(api.createWorkPackage).mockRejectedValueOnce(new Error("Could not create the work package."));
    render(<V2Frame><ProjectOverview id="p1" /></V2Frame>);
    await screen.findByRole("heading", { name: "Work Packages" });
    fireEvent.click(screen.getByRole("button", { name: "Suggest with AI" }));
    fireEvent.click(await screen.findByRole("button", { name: "Add Battery tests" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not create the work package.");
    // The failed suggestion stays listed so the user can try again.
    expect(screen.getByText("Battery tests")).toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });
});
