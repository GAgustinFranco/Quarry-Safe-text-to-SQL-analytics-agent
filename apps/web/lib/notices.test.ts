import { describe, expect, it } from "vitest";

import type { AgentEvent } from "./api/events";
import { canReview, overThreshold, turnNotice } from "./notices";

const done = (fields: object) => [{ type: "done", seq: 9, run_id: "r", ...fields }] as AgentEvent[];
const paused = [
  { type: "approval_required", seq: 2, run_id: "r", sql: "SELECT 1", cost: 182340.5, threshold: 50000 },
  { type: "done", seq: 3, run_id: "r", status: "awaiting_approval" },
] as AgentEvent[];

describe("overThreshold", () => {
  it("says how many times over, without a false 1 times", () => {
    expect(overThreshold(182340.5, 50000)).toBe("3.6 times the approval threshold");
    expect(overThreshold(1.234e9, 1e5)).toBe("12,340 times the approval threshold");
    expect(overThreshold(100001, 100000)).toBe("just above the approval threshold");
  });
});

describe("turnNotice", () => {
  it("shows nothing for an answer", () => {
    expect(turnNotice(done({ status: "answered" }))).toBeUndefined();
  });

  it("does not present the user's own rejection as an error", () => {
    expect(turnNotice(done({ status: "rejected" }))?.tone).toBe("neutral");
  });

  it("gives the validator's reason once, and mentions the SQL only when there is some", () => {
    const error = "Rejected by the safety validator: Table users is not allowed.";
    expect(turnNotice(done({ status: "blocked", error, sql: "SELECT 1" }))).toMatchObject({
      reason: "Table users is not allowed.",
      next: "This query did not run. Rephrase the question, or edit the SQL below.",
    });
    expect(turnNotice(done({ status: "blocked", error }))?.next).not.toContain("SQL below");
  });

  it("keeps the review open when the decision could not be sent", () => {
    const failure = { message: "Too many requests", status: 429 };
    expect(turnNotice(paused, failure)).toMatchObject({ tone: "error", title: "Your decision did not go through" });
    expect(canReview(paused, failure)).toBe(true);
    expect(canReview(paused, { message: "Connection lost" })).toBe(true);
  });

  it("closes the review when the API says the run is not waiting", () => {
    expect(canReview(paused, { message: "Run is not waiting for approval", status: 409 })).toBe(false);
  });

  it("shows the failure of a run that broke after it was approved", () => {
    const broken = [...paused, { type: "run_started", seq: 4 }, { type: "error", seq: 5, code: "internal_error", message: "boom" }] as AgentEvent[];
    expect(turnNotice(broken)).toMatchObject({ tone: "error", reason: "boom" });
    expect(canReview(broken)).toBe(false);
    expect(turnNotice(broken.slice(0, 3))?.reason).toContain("connection closed");
  });
});
