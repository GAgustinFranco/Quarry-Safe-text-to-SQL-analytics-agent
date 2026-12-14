import { describe, expect, it } from "vitest";

import { apiBaseUrl, publicApiUrl } from "./config";

describe("publicApiUrl", () => {
  it("is undefined when unset or blank, so the /api rewrite is used", () => {
    expect(publicApiUrl(undefined)).toBeUndefined();
    expect(publicApiUrl("  ")).toBeUndefined();
  });

  it("strips trailing slashes", () => {
    expect(publicApiUrl(" https://quarry-api.onrender.com/ ")).toBe("https://quarry-api.onrender.com");
  });
});

describe("apiBaseUrl", () => {
  it("falls back to localhost when unset or blank", () => {
    expect(apiBaseUrl(undefined)).toBe("http://localhost:8000");
    expect(apiBaseUrl("  ")).toBe("http://localhost:8000");
  });

  it("strips trailing slashes", () => {
    expect(apiBaseUrl("https://api.example.com//")).toBe("https://api.example.com");
  });
});
