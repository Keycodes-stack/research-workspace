import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import AnswerCard from "@/components/v2/ask/AnswerCard";
import type { AskResult } from "@/lib/types";

/**
 * An Ask answer renders with its claims, sources and judge statement — and nothing else. Asking a question
 * creates no work package, so there is no "Saved as WP-x in this project" line and no "Open work package" link.
 */
const result: AskResult = {
  message_id: "m1", kind: "consensus", reason: "", content: "Stable at 4 C for twelve weeks.",
  claims: [{ text: "Stable at 4 C for twelve weeks", chunk_ids: ["c1"], quote: "stable at 4 C",
             conditions: null, confirmed: true, match_kind: "exact", match_score: 1, seals: {} }],
  disagreement: null, top_similarity: 0.9,
  verification: { status: "complete", verified: 1, purged: 0 },
  gate: { threshold: 0.76, top_similarity: 0.9, passed: true, corrupt_chunks_dropped: 0,
          evidence_from: "saved_sources", saved_sources: 1, papers_read: 1 },
  chunks: {
    c1: { label: "Liquid study.pdf, doi:10.1/x", source_id: "s1", filename: "liquid.pdf", doi: "10.1/x",
          page_start: 1, page_end: 1, sha256: "x", text: "Samples were stable at 4 C for twelve weeks.",
          origin: "user_upload", url: "https://doi.org/10.1/x" },
  },
  models: null, statement: "Both models agree: stable at 4 C for twelve weeks.",
};

describe("AnswerCard without a work package", () => {
  it("renders the answer with its sources and no saved-as line", () => {
    render(<AnswerCard result={result} />);
    expect(screen.getByRole("heading", { name: "Answer" })).toBeInTheDocument();
    expect(screen.getByText("Stable at 4 C for twelve weeks")).toBeInTheDocument();
    expect(screen.getByText("Both models agree: stable at 4 C for twelve weeks.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Sources (1)" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Liquid study" }))
      .toHaveAttribute("href", "https://doi.org/10.1/x");
    expect(screen.queryByText(/Saved as/)).toBeNull();
    expect(screen.queryByRole("link", { name: "Open work package" })).toBeNull();
  });
});
