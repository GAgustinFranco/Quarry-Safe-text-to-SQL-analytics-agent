import { describe, expect, it } from "vitest";

import { type KeyValueStore, clearToken, loadToken, saveToken } from "./auth";

function memoryStore(): KeyValueStore & { data: Map<string, string> } {
  const data = new Map<string, string>();
  return {
    data,
    getItem: (k) => data.get(k) ?? null,
    setItem: (k, v) => void data.set(k, v),
    removeItem: (k) => void data.delete(k),
  };
}

describe("token storage", () => {
  it("returns the token until it expires", () => {
    const store = memoryStore();
    saveToken("t", 60, store, 1_000);
    expect(loadToken(store, 1_000)).toBe("t");
    expect(loadToken(store, 61_000)).toBeNull();
    expect(store.data.size).toBe(0);
  });

  it("drops malformed values and clears", () => {
    const store = memoryStore();
    store.setItem("quarry.session", "{bad");
    expect(loadToken(store)).toBeNull();
    saveToken("t", 60, store);
    clearToken(store);
    expect(loadToken(store)).toBeNull();
  });
});
