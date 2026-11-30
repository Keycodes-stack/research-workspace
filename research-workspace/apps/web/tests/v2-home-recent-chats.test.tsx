import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ChatRow } from "@/lib/types";

const projects = [
  { id: "p1", name: "DNA heat study", mode: "open_discovery", meta: {} },
];

// A run thread and a plain chat, in server order (most recent first), plus enough
// extra rows to prove the list still shows only the first five.
const chats: ChatRow[] = [
  { id: "run-chat", title: "Solid-State Batteries", created_at: "2026-11-30T10:00:00Z", updated_at: "2026-11-30T10:05:00Z", turns: 3, kind: "research", task_id: "task-1" },
  { id: "chat-plain", title: "Does heat damage DNA?", created_at: "2026-11-30T09:00:00Z", updated_at: "2026-11-30T09:05:00Z", turns: 2 },
  { id: "chat-3", title: "Third chat", created_at: "2026-11-29T10:00:00Z", updated_at: "2026-11-29T10:00:00Z", turns: 1 },
  { id: "chat-4", title: "Fourth chat", created_at: "2026-11-29T09:00:00Z", updated_at: "2026-11-29T09:00:00Z", turns: 1 },
  { id: "chat-5", title: "Fifth chat", created_at: "2026-11-29T08:00:00Z", updated_at: "2026-11-29T08:00:00Z", turns: 1 },
  { id: "chat-6", title: "Sixth chat", created_at: "2026-11-29T07:00:00Z", updated_at: "2026-11-29T07:00:00Z", turns: 1 },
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

describe("Home Recent chats", () => {
  it("shows a research row like a chat row, with a Research label and the same chat link", async () => {
    render(<V2Frame><HomePage /></V2Frame>);
    // Wait for the rows to load before reading the list (the heading renders first).
    await screen.findByRole("link", { name: "Solid-State Batteries" });
    const section = screen.getByRole("heading", { name: "Recent chats" });
    const list = section.parentElement!.querySelector("ul")!;
    const runLink = within(list).getByRole("link", { name: "Solid-State Batteries" });
    expect(runLink).toHaveAttribute("href", "/projects/p1/ask/run-chat");
    expect(within(list).getByText("Research")).toBeInTheDocument();
  });

  it("shows a plain chat row unchanged, with no Research label", async () => {
    render(<V2Frame><HomePage /></V2Frame>);
    await screen.findByRole("link", { name: "Does heat damage DNA?" });
    const section = screen.getByRole("heading", { name: "Recent chats" });
    const list = section.parentElement!.querySelector("ul")!;
    const plainLink = within(list).getByRole("link", { name: "Does heat damage DNA?" });
    expect(plainLink).toHaveAttribute("href", "/projects/p1/ask/chat-plain");
    expect(within(list).getAllByText("Research")).toHaveLength(1);   // only the research row carries one
  });

  it("still shows only the first five rows, in server order", async () => {
    render(<V2Frame><HomePage /></V2Frame>);
    await screen.findByRole("link", { name: "Fifth chat" });
    const section = screen.getByRole("heading", { name: "Recent chats" });
    const list = section.parentElement!.querySelector("ul")!;
    const links = within(list).getAllByRole("link");
    expect(links.map((l) => l.textContent)).toEqual([
      "Solid-State Batteries", "Does heat damage DNA?", "Third chat", "Fourth chat", "Fifth chat"]);
    expect(within(list).queryByRole("link", { name: "Sixth chat" })).toBeNull();
  });

  it("accepts ChatRow with and without the optional kind and task_id", () => {
    // Type-checked by tsc: the optional fields may be present, absent, or 'chat'.
    const withKind: ChatRow = { id: "a", title: "t", created_at: "", updated_at: "", turns: 0, kind: "research", task_id: "task-1" };
    const plain: ChatRow = { id: "b", title: "t", created_at: "", updated_at: "", turns: 0 };
    const chatKind: ChatRow = { ...plain, id: "c", kind: "chat" };
    expect([withKind, plain, chatKind].map((r) => r.id)).toEqual(["a", "b", "c"]);
  });
});
