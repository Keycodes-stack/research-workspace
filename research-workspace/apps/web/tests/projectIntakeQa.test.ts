import { describe, expect, it } from "vitest";
import { parseIntakeAnswers } from "@/lib/projectIntake";

describe("parseIntakeAnswers", () => {
  it("turns the wizard's submitted Q/A blocks back into pairs", () => {
    expect(parseIntakeAnswers(
      "Q: When would you like the project to start and finish?\nA: Jan – Jun 2027 (6 months)\n\n" +
      "Q: What budget range are you planning for?\nA: $50k – $100k",
    )).toEqual([
      { question: "When would you like the project to start and finish?", answer: "Jan – Jun 2027 (6 months)" },
      { question: "What budget range are you planning for?", answer: "$50k – $100k" },
    ]);
  });

  it("drops blocks with no question, no answer, or the wrong shape", () => {
    expect(parseIntakeAnswers(
      "Q: What should this project cover?\nA: \n\n" +
      "Q: \nA: Something\n\n" +
      "Just some free text, not a Q/A block\n\n" +
      "Q: What deliverable do you expect?\nA: A feasibility report with a recommendation",
    )).toEqual([
      { question: "What deliverable do you expect?", answer: "A feasibility report with a recommendation" },
    ]);
    expect(parseIntakeAnswers("")).toEqual([]);
  });

  it("keeps a multi-choice answer joined with commas as one answer", () => {
    expect(parseIntakeAnswers("Q: What should this project cover?\nA: Technical feasibility only, Feasibility plus a pilot")).toEqual([
      { question: "What should this project cover?", answer: "Technical feasibility only, Feasibility plus a pilot" },
    ]);
  });
});
