import { beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, describe as describeApiError } from "@/lib/api";

/** FastAPI 422 detail for one failing field, in pydantic's {loc, msg, type} shape. */
const err422 = (loc: (string | number)[], msg: string, type: string, input?: unknown) =>
  ({ detail: [{ loc, msg, type, ...(input !== undefined ? { input } : {}) }] });

function jsonResponse(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => (typeof body === "string" ? body : JSON.stringify(body)),
  } as Response;
}

const completeBody = {
  name: "Test project",
  mode: "open_discovery",
  meta: {},
  charter: {},
  work_packages: [],
} as never;

describe("create-project 422 errors name the failing field", () => {
  it("names an unavailable model panel, with the rejected value when given", () => {
    expect(describeApiError(err422(
      ["body", "research_settings", "panel"],
      "Input should be 'oss-gemini' or 'gemini-qwen'", "literal_error", "gpt-5",
    ), 422)).toBe("Model panel 'gpt-5' is not available");
  });

  it("names an unavailable model panel without the value when none is echoed back", () => {
    expect(describeApiError(err422(
      ["body", "research_settings", "panel"],
      "Input should be 'oss-gemini' or 'gemini-qwen'", "literal_error",
    ), 422)).toBe("Model panel is not available");
  });

  it("reads the panel location with or without the leading 'body' segment", () => {
    expect(describeApiError(err422(
      ["research_settings", "panel"],
      "Input should be 'oss-gemini' or 'gemini-qwen'", "literal_error", "gpt-5",
    ), 422)).toBe("Model panel 'gpt-5' is not available");
  });

  it("names an unknown source selection", () => {
    expect(describeApiError(err422(
      ["body", "research_settings", "repo_ids"],
      "Value error, unknown repository id(s): r9", "value_error",
    ), 422)).toBe("Unknown source selected");
  });

  it("names a project name that is too long, with its limit", () => {
    expect(describeApiError(err422(
      ["body", "name"], "String should have at most 200 characters", "string_too_long",
    ), 422)).toBe("Project name is too long (max 200 characters)");
  });

  it("names a missing project name", () => {
    expect(describeApiError(err422(["body", "name"], "Field required", "missing"), 422))
      .toBe("Project name is missing");
  });

  it("names a work package brief that is too long", () => {
    expect(describeApiError(err422(
      ["body", "work_packages", 0, "brief"],
      "String should have at most 10000 characters", "string_too_long",
    ), 422)).toBe("Work package brief is too long");
  });

  it("names a work package title that is too long, with its limit", () => {
    expect(describeApiError(err422(
      ["body", "work_packages", 2, "title"],
      "String should have at most 300 characters", "string_too_long",
    ), 422)).toBe("Work package title is too long (max 300 characters)");
  });

  it("names project details that are too large", () => {
    expect(describeApiError(err422(
      ["body", "charter"], "Value error, charter is too large", "value_error",
    ), 422)).toBe("Project details are too large — shorten the draft");
  });

  it("names oversized insights the same way as an oversized charter", () => {
    expect(describeApiError(err422(
      ["body", "insights"], "Value error, charter is too large", "value_error",
    ), 422)).toBe("Project details are too large — shorten the draft");
  });

  it("names too many work packages, with the limit", () => {
    expect(describeApiError(err422(
      ["body", "work_packages"], "List should have at most 12 items", "too_long",
    ), 422)).toBe("Too many work packages (max 12)");
  });

  it("names an unavailable research mode and reasoning option", () => {
    expect(describeApiError(err422(
      ["body", "mode"], "Input should be 'open_discovery' or 'closed_repository'", "literal_error",
    ), 422)).toBe("Research mode is not available");
    expect(describeApiError(err422(
      ["body", "research_settings", "reasoning"],
      "Input should be 'balanced', 'deep' or 'fast'", "literal_error",
    ), 422)).toBe("Reasoning option is not available");
  });

  it("falls back to the generic message for an empty detail array", () => {
    expect(describeApiError({ detail: [] }, 422)).toBe("The request was not valid.");
  });

  it("falls back to the generic message for unshaped detail entries", () => {
    expect(describeApiError({ detail: [{}] }, 422)).toBe("The request was not valid.");
    expect(describeApiError({ detail: [{ loc: "nope", msg: 42 }] }, 422)).toBe("The request was not valid.");
    expect(describeApiError({ detail: ["junk", null, 7] }, 422)).toBe("The request was not valid.");
    expect(describeApiError({ detail: [{ loc: ["body"], msg: "x", type: "value_error" }] }, 422))
      .toBe("The request was not valid.");
  });

  it("never shows raw JSON or a pydantic type name", () => {
    const message = describeApiError(err422(
      ["body", "research_settings", "panel"],
      "Input should be 'oss-gemini' or 'gemini-qwen'", "literal_error", "gpt-5",
    ), 422);
    expect(message).not.toContain("literal_error");
    expect(message).not.toContain("{");
    expect(message).not.toContain("oss-gemini");
  });

  it("leaves the other describe() branches untouched", () => {
    expect(describeApiError({ detail: "Something broke" }, 500)).toBe("Something broke");
    expect(describeApiError({ error: "budget_exceeded" }, 402))
      .toBe("This project's monthly model-call budget is used up. Ask an admin to raise it.");
    expect(describeApiError(null, 500)).toBe("Request failed (500)");
  });
});

describe("createProjectComplete error and success paths", () => {
  beforeEach(() => { vi.restoreAllMocks(); });

  it("a 422 from the server rejects with the named-field message the wizard shows", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse(422, err422(
      ["body", "research_settings", "panel"],
      "Input should be 'oss-gemini' or 'gemini-qwen'", "literal_error", "gpt-5",
    )));
    let caught: unknown;
    try { await api.createProjectComplete(completeBody); } catch (e) { caught = e; }
    expect(caught).toBeInstanceOf(ApiError);
    expect((caught as ApiError).status).toBe(422);
    expect((caught as Error).message).toBe("Model panel 'gpt-5' is not available");
  });

  it("a successful create is unaffected: it resolves with the created project", async () => {
    const created = { id: "p1", name: "Test project", work_packages: [{ id: "t1", title: "WP 1" }] };
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(jsonResponse(200, created));
    await expect(api.createProjectComplete(completeBody)).resolves.toEqual(created);
    expect(fetchSpy).toHaveBeenCalledOnce();
    expect(String(fetchSpy.mock.calls[0]?.[0])).toContain("/projects/complete");
  });
});
