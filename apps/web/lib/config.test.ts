import { describe, expect, it } from "vitest";

import { apiBaseUrl } from "./config";

describe("apiBaseUrl", () => {
  it("falls back to localhost when unset or blank", () => {
    expect(apiBaseUrl(undefined)).toBe("http://localhost:8000");
    expect(apiBaseUrl("  ")).toBe("http://localhost:8000");
  });

  it("strips trailing slashes", () => {
    expect(apiBaseUrl("https://api.example.com//")).toBe("https://api.example.com");
  });
});
