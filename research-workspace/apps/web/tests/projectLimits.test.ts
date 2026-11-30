import { describe, expect, it } from "vitest";
import { EMPTY_PROJECT_DRAFT, charterOverLimits, CHARTER_JSON_MAX_CHARS, FIELD_LIMITS, LIST_LIMITS, ROW_LIMITS, type ProjectDraft } from "@/lib/projectIntake";

/** A draft with every field at its own limit — the largest charter the wizard's per-field limits allow
 *  (~52k of JSON). It fits every per-field limit, so only a total-size check could flag it. */
function maxedDraft(): ProjectDraft {
  const draft: ProjectDraft = { ...EMPTY_PROJECT_DRAFT };
  for (const [key, limit] of Object.entries(FIELD_LIMITS)) {
    (draft as unknown as Record<string, unknown>)[key] = "x".repeat(limit);
  }
  draft.departments = Array.from({ length: LIST_LIMITS.departments.max }, () => "d".repeat(LIST_LIMITS.departments.item));
  draft.teams = Array.from({ length: LIST_LIMITS.teams.max }, () => "t".repeat(LIST_LIMITS.teams.item));
  draft.reg_controls = Array.from({ length: LIST_LIMITS.reg_controls.max }, () => "c".repeat(LIST_LIMITS.reg_controls.item));
  draft.core_team_ids = Array.from({ length: LIST_LIMITS.core_team_ids.max }, () => "p".repeat(LIST_LIMITS.core_team_ids.item));
  draft.workstreams = Array.from({ length: ROW_LIMITS.workstreams.max }, () => ({
    name: "n".repeat(ROW_LIMITS.workstreams.fields.name), department: "d".repeat(ROW_LIMITS.workstreams.fields.department),
    team: "t".repeat(ROW_LIMITS.workstreams.fields.team), output: "o".repeat(ROW_LIMITS.workstreams.fields.output),
    owner: "o".repeat(ROW_LIMITS.workstreams.fields.owner), reviewer: "r".repeat(ROW_LIMITS.workstreams.fields.reviewer),
    start: "2026-01-01", due: "2026-01-02", dependencies: "d".repeat(ROW_LIMITS.workstreams.fields.dependencies),
  }));
  draft.gates = Array.from({ length: ROW_LIMITS.gates.max }, () => ({
    name: "n".repeat(ROW_LIMITS.gates.fields.name), owner: "o".repeat(ROW_LIMITS.gates.fields.owner),
    approver: "a".repeat(ROW_LIMITS.gates.fields.approver), date: "2026-01-01",
    criteria: "c".repeat(ROW_LIMITS.gates.fields.criteria), workstreams: [],
  }));
  draft.risks = Array.from({ length: ROW_LIMITS.risks.max }, () => ({
    risk: "r".repeat(ROW_LIMITS.risks.fields.risk), owner: "o".repeat(ROW_LIMITS.risks.fields.owner),
    severity: "Medium", response: "r".repeat(ROW_LIMITS.risks.fields.response),
  }));
  return draft;
}

describe("charter limits", () => {
  it("accepts a draft that fits every limit", () => {
    expect(charterOverLimits({ ...EMPTY_PROJECT_DRAFT, objective: "Assess solar." })).toEqual([]);
  });
  it("reports text over its limit instead of trimming it", () => {
    const over = "x".repeat(FIELD_LIMITS.objective + 1);
    expect(charterOverLimits({ ...EMPTY_PROJECT_DRAFT, objective: over })).toEqual([
      `objective (${FIELD_LIMITS.objective + 1} of ${FIELD_LIMITS.objective} characters)`,
    ]);
  });
  it("reports too many workstreams and long workstream fields", () => {
    const row = { name: "a", department: "", team: "", output: "", owner: "", reviewer: "", start: "", due: "", dependencies: "" };
    const problems = charterOverLimits({ ...EMPTY_PROJECT_DRAFT, workstreams: Array.from({ length: 9 }, () => row) });
    expect(problems).toEqual(["workstreams (9 of at most 8)"]);
  });
  it("does not flag a ~52k draft the wizard itself can produce (the old 40k cap rejected it)", () => {
    const draft = maxedDraft();
    const size = JSON.stringify(draft).length;
    expect(size).toBeGreaterThan(40_000);
    expect(size).toBeLessThanOrEqual(CHARTER_JSON_MAX_CHARS);
    expect(charterOverLimits(draft)).toEqual([]);
  });
  it("flags a draft whose charter JSON exceeds the 100k cap", () => {
    const draft = { ...EMPTY_PROJECT_DRAFT, background: "x".repeat(CHARTER_JSON_MAX_CHARS + 1) };
    expect(charterOverLimits(draft)).toContain(
      `charter (${JSON.stringify(draft).length} of at most ${CHARTER_JSON_MAX_CHARS} characters)`,
    );
  });
});
