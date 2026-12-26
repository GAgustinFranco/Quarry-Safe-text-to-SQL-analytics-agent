import { describe, expect, it } from "vitest";

import { ApiError } from "./api/client";
import { loginFailure } from "./login";

describe("loginFailure", () => {
  it("tells a wrong password from a server without the demo account", () => {
    const err = new ApiError(401, "Invalid credentials");
    expect(loginFailure(err, "own").message).toMatch(/wrong email or password/i);
    expect(loginFailure(err, "demo").message).toMatch(/no demo account/i);
  });

  it("reads the wait from the API's 429 message", () => {
    const failure = loginFailure(new ApiError(429, "Too many requests. Please try again in 42 seconds."), "demo");
    expect(failure.retryAfter).toBe(42);
    expect(failure.message).toContain("42 seconds");
  });

  it("falls back to a minute when the 429 gives no wait", () => {
    expect(loginFailure(new ApiError(429, "Slow down"), "own").retryAfter).toBe(60);
  });

  it("explains network errors and 5xx as a server that is still starting", () => {
    for (const err of [new TypeError("Failed to fetch"), new ApiError(502, "Request failed (HTTP 502)")]) {
      expect(loginFailure(err, "demo")).toMatchObject({ retryAfter: 0, message: expect.stringMatching(/still be starting/) });
    }
  });

  it("keeps the API's own message for anything else", () => {
    expect(loginFailure(new ApiError(422, "Bad email"), "own").message).toBe("Bad email");
  });
});
