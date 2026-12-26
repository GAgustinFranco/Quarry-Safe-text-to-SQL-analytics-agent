import type { AgentEvent } from "./api/events";
import { lastDone, pendingApproval, runError, shortNumber } from "./results";

export type NoticeTone = "neutral" | "warn" | "error";

/** What the chat shows instead of an answer: what happened, why, and what the user can do. */
export interface NoticeText {
  tone: NoticeTone;
  title: string;
  reason?: string;
  next?: string;
}

/** A request that failed or was cut; `status` is missing when the API never answered. */
export interface RequestFailure {
  message: string;
  status?: number;
}

/** The API answers these to a decision on a run that is gone or already decided: trying again cannot work. */
const CLOSED = new Set([404, 409]);

/** How far a cost is above the threshold, as the end of the sentence "Its estimated cost is ...". */
export function overThreshold(cost: number, threshold: number): string {
  const ratio = cost / threshold;
  if (!Number.isFinite(ratio) || ratio < 1.1) return "just above the approval threshold";
  const times = shortNumber(ratio >= 10 ? Math.round(ratio) : Math.round(ratio * 10) / 10);
  return `${times} times the approval threshold`;
}

/** Whether the user can still decide on a paused run (not after the API said it is closed). */
export function canReview(events: readonly AgentEvent[], failure?: RequestFailure): boolean {
  return pendingApproval(events) !== undefined && !CLOSED.has(failure?.status ?? 0);
}

/** The notice of a finished turn, or undefined when it was answered. */
export function turnNotice(events: readonly AgentEvent[], failure?: RequestFailure): NoticeText | undefined {
  const request = pendingApproval(events);
  if (failure) {
    if (!request) return { tone: "error", title: "The question was not completed", reason: failure.message, next: "You can ask it again." };
    return canReview(events, failure)
      ? { tone: "error", title: "Your decision did not go through", reason: failure.message, next: "Review the query to decide again." }
      : { tone: "error", title: "This query is no longer open for review", reason: failure.message, next: "You can ask the question again." };
  }
  const done = lastDone(events);
  if (!done) {
    const reason = runError(events)?.message ?? "The connection closed before the result arrived.";
    return { tone: "error", title: "The question was not completed", reason, next: "You can ask it again." };
  }
  switch (done.status) {
    case "answered":
      return undefined;
    case "needs_clarification":
      return { tone: "warn", title: "Needs clarification", reason: done.clarification ?? "Rephrase the question with more detail." };
    case "awaiting_approval":
      return {
        tone: "warn",
        title: "Waiting for your approval",
        reason: request && `Its estimated cost is ${overThreshold(request.cost, request.threshold)}.`,
        next: "This query has not run yet.",
      };
    case "rejected":
      return { tone: "neutral", title: "You rejected this query", next: "It did not run." };
    case "blocked":
      return {
        tone: "error",
        title: "Blocked by the safety check",
        reason: done.error?.replace(/^Rejected by the safety validator: /, ""),
        next: `This query did not run. Rephrase the question${done.sql ? ", or edit the SQL below" : ""}.`,
      };
    case "failed":
      return {
        tone: "error",
        title: "The query failed",
        reason: done.error ?? undefined,
        next: `Rephrase the question${done.sql ? ", or edit the SQL below" : ""}.`,
      };
    case "error":
      return { tone: "error", title: "The question was not completed", reason: done.error ?? undefined, next: "You can ask it again in a moment." };
  }
}
