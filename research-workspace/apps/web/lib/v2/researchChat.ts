import { api } from "@/lib/api";

/**
 * The work package's research chat thread: the task's most recent thread, or a new one
 * ("<title> — research") when it has none. Opening the chat only — this never starts a run,
 * a re-run, or any model call. The same thread Run again uses, so Chat and Run always land
 * in the same chat: one thread per work package, never a second one.
 */
export async function researchChatThreadId(taskId: string, knownTitle?: string): Promise<string> {
  const detail = await api.task(taskId);
  const existing = detail.threads?.[0];
  if (existing) return existing.id;
  return (await api.createThread(taskId, `${knownTitle ?? detail.title} — research`)).id;
}
