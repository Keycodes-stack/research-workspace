import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ChatRow } from "@/lib/types";

const projects = [
  { id: "p1", name: "DNA heat study", mode: "open_discovery", meta: {} },
];

// A failed run's thread arrives from LIST_CHATS exactly like a live run's: kind 'research',
// title fallen back to the work package title, no status on the row. The list has no status
// filter client-side, so the failed thread must render like any other research row — with its
// Research pill and its chat link — and open the chat, where the run renders as AnswerError.
const chats: ChatRow[] = [
  { id: "run-failed", title: "Solid-State Batteries", created_at: "2026-11-30T10:00:00Z", updated_at: "2026-11-30T10:05:00Z", turns: 0, kind: "research", task_id: "task-1" },
  { id: "run-untitled", title: "", created_at: "2026-11-30T09:30:00Z", updated_at: "2026-11-30T09:35:00Z", turns: 0, kind: "research", task_id: "task-2" },
  { id: "chat-plain", title: "Does heat damage DNA?", created_at: "2026-11-30T09:00:00Z", updated_at: "2026-11-30T09:05:00Z", turns: 2 },
];

vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/home",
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
    chats: vi.fn(async () => chats),
    sources: vi.fn(async () => []),
    createChat: vi.fn(async () => ({ id: "chat1", title: "t" })),
    messages: vi.fn(async () => []),
    progress: vi.fn(async () => []),
    askOpen: vi.fn(async () => ({})),
    upload: vi.fn(async () => ({ source_id: "s9" })),
  },
  getToken: () => "t", setToken: () => {}, consumeTokenFragment: () => {}, ApiError: class extends Error {},
}));

import V2Frame from "@/components/v2/V2Frame";
import HomePage from "@/app/(v2)/(app)/home/page";

beforeEach(() => { vi.clearAllMocks(); localStorage.clear(); sessionStorage.clear(); });

const recentList = async () => {
  render(<V2Frame><HomePage /></V2Frame>);
  await screen.findByRole("link", { name: "Solid-State Batteries" });
  const section = screen.getByRole("heading", { name: "Recent chats" });
  return section.parentElement!.querySelector("ul")!;
};

describe("Home Recent chats: failed run threads", () => {
  it("shows a failed run's thread like a live run's row, with a Research pill and the chat link", async () => {
    const list = await recentList();
    const runLink = within(list).getByRole("link", { name: "Solid-State Batteries" });
    expect(runLink).toHaveAttribute("href", "/projects/p1/ask/run-failed");
    expect(within(list).getAllByText("Research")).toHaveLength(2);   // both research rows carry one
  });

  it("falls back to 'Untitled chat' when a failed run's thread has no title, still with its pill", async () => {
    const list = await recentList();
    const untitled = within(list).getByRole("link", { name: "Untitled chat" });
    expect(untitled).toHaveAttribute("href", "/projects/p1/ask/run-untitled");
  });

  it("keeps the plain chat row unchanged, with no Research pill of its own", async () => {
    const list = await recentList();
    const plainLink = within(list).getByRole("link", { name: "Does heat damage DNA?" });
    expect(plainLink).toHaveAttribute("href", "/projects/p1/ask/chat-plain");
    expect(within(list).getAllByRole("link")).toHaveLength(3);
  });
});
