import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

const projects = [
  { id: "p1", slug: "solid-state-batteries-p1", code: "P-046", name: "Solid-State Batteries for Electric Vehicles 2030", mode: "open_discovery", status: "Active", work_packages: 1, progress: 75, meta: {} },
  { id: "p2", slug: "perovskite-degradation-p2", code: "P-002", name: "Perovskite Degradation", mode: "open_discovery", status: "Active", work_packages: 0, progress: null, meta: {} },
  { id: "p3", slug: null, code: "P-010", name: "mRNA Vaccine Stability", mode: "open_discovery", status: "In Progress", work_packages: 2, progress: 42, meta: {} },
];

const push = vi.fn();
vi.mock("@/lib/api", () => ({
  api: {
    projects: vi.fn(async () => projects),
  },
  getToken: () => "t", setToken: () => {}, consumeTokenFragment: () => {}, ApiError: class extends Error {},
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }), useSearchParams: () => new URLSearchParams(), usePathname: () => "/home" }));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => <a href={href} {...rest}>{children}</a>,
}));
vi.mock("next/image", () => ({ default: ({ alt }: { alt: string }) => <img alt={alt} /> }));

import V2Frame from "@/components/v2/V2Frame";
import TopBar from "@/components/v2/dashboard/TopBar";

const renderBar = () => render(<V2Frame><TopBar current="Home" /></V2Frame>);
const searchBox = () => screen.getByLabelText("Search projects");

beforeEach(() => vi.clearAllMocks());

describe("TopBar project search", () => {
  it("matches by name or code, case-insensitively, and shows the code with each match", async () => {
    renderBar();
    await userEvent.type(searchBox(), "solid-state");
    expect(await screen.findByRole("option", { name: /Solid-State Batteries/ })).toBeInTheDocument();
    expect(screen.getByText("P-046")).toBeInTheDocument();
    expect(screen.queryByText("Perovskite Degradation")).toBeNull();

    await userEvent.clear(searchBox());
    await userEvent.type(searchBox(), "p-002");
    expect(await screen.findByRole("option", { name: /Perovskite Degradation/ })).toBeInTheDocument();
    expect(screen.queryByText("Solid-State Batteries for Electric Vehicles 2030")).toBeNull();
  });

  it("clicking a match navigates to that project (slug when it has one, id otherwise)", async () => {
    renderBar();
    await userEvent.type(searchBox(), "mrna");
    const match = await screen.findByRole("option", { name: /mRNA Vaccine Stability/ });
    expect(match.querySelector("a")?.getAttribute("href")).toBe("/projects/p3"); // no slug -> id
    await userEvent.click(match.querySelector("a")!);
    expect(screen.queryByRole("listbox")).toBeNull(); // dropdown closes after picking

    await userEvent.type(searchBox(), "perovskite");
    const slugMatch = await screen.findByRole("option", { name: /Perovskite Degradation/ });
    expect(slugMatch.querySelector("a")?.getAttribute("href")).toBe("/projects/perovskite-degradation-p2");
  });

  it("Enter navigates to the first match", async () => {
    renderBar();
    await userEvent.type(searchBox(), "solid-state{Enter}");
    await waitFor(() => expect(push).toHaveBeenCalledWith("/projects/solid-state-batteries-p1"));
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("shows a no-matches line when nothing matches, and Enter does nothing", async () => {
    renderBar();
    await userEvent.type(searchBox(), "zzz-no-such-project");
    expect(await screen.findByText(/No projects match “zzz-no-such-project”/)).toBeInTheDocument();
    expect(screen.queryByRole("option")).toBeNull();
    fireEvent.keyDown(searchBox(), { key: "Enter" });
    expect(push).not.toHaveBeenCalled();
  });

  it("stays empty (no dropdown) until the user types", async () => {
    renderBar();
    expect(screen.queryByRole("listbox")).toBeNull();
    fireEvent.focus(searchBox());
    expect(screen.queryByRole("listbox")).toBeNull();
  });
});
