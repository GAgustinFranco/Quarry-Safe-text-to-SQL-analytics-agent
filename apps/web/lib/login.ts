import { ApiError } from "./api/client";

/** The public, read-only demo account from the README. Not a secret: anyone may use it. */
export const DEMO_ACCOUNT = { email: "demo@quarry.example", password: "demoquarry2026!" };

export type Account = "demo" | "own";

export interface LoginFailure {
  account: Account;
  message: string;
  /** Seconds to wait before another attempt can succeed (429). */
  retryAfter: number;
  /** The server does not know the demo account, so the visitor needs their own. */
  noAccount?: boolean;
}

/** What went wrong with a sign-in and what to do about it, in words for the visitor. */
export function loginFailure(err: unknown, account: Account): LoginFailure {
  const failure = (message: string, retryAfter = 0): LoginFailure => ({ account, message, retryAfter });
  if (!(err instanceof ApiError) || err.status >= 500) {
    return failure("Quarry's server did not answer. It may still be starting: wait a few seconds and try again.");
  }
  if (err.status === 401) {
    return account === "demo"
      ? { ...failure("This server has no demo account. Sign in with your own account instead."), noAccount: true }
      : failure("Wrong email or password. Check both and try again.");
  }
  if (err.status === 429) {
    // The API states the wait in the message; the Retry-After header is not readable cross-origin.
    const seconds = Number(/(\d+) seconds?/.exec(err.message)?.[1] ?? 60);
    return failure(`Too many sign-in attempts from your network. Wait ${seconds} seconds and try again.`, seconds);
  }
  return failure(err.message);
}
