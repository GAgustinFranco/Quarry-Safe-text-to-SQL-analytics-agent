import { describe, expect, it, vi } from "vitest";

import { ApiError, createApi, errorMessage } from "./client";

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

function setup(respond: (req: Request) => Response, token: string | null = "tok") {
  const seen: Request[] = [];
  const fetch = vi.fn(async (input: RequestInfo | URL) => {
    const req = input as Request;
    seen.push(req);
    return respond(req);
  });
  const api = createApi({ getToken: () => token, baseUrl: "http://api.test", fetch });
  return { api, seen };
}

describe("createApi", () => {
  it("logs in with a JSON body", async () => {
    const { api, seen } = setup(() => json(200, { access_token: "a", expires_in: 3600, token_type: "bearer" }), null);
    await expect(api.login("u@x.io", "pw")).resolves.toMatchObject({ access_token: "a" });
    expect(seen[0].url).toBe("http://api.test/auth/token");
    expect(await seen[0].json()).toEqual({ email: "u@x.io", password: "pw" });
    expect(seen[0].headers.get("Authorization")).toBeNull();
  });

  it("reads the data source with its warnings", async () => {
    const body = { kind: "external", database: "shop", allowed_tables: ["sales"], read_only: true, warnings: ["w"], failures: [] };
    const { api, seen } = setup(() => json(200, body));
    await expect(api.datasource()).resolves.toEqual(body);
    expect(seen[0].url).toBe("http://api.test/datasource");
    expect(seen[0].headers.get("Authorization")).toBe("Bearer tok");
  });

  it("raises ApiError with the API detail", async () => {
    const { api } = setup(() => json(401, { detail: "Invalid credentials" }), null);
    await expect(api.login("u@x.io", "bad")).rejects.toEqual(new ApiError(401, "Invalid credentials"));
  });

  it("sends the bearer token and streams run events", async () => {
    const sse = 'data: {"type":"run_started","seq":1,"run_id":"r"}\n\ndata: {"type":"done","seq":2,"run_id":"r","status":"answered"}\n\n';
    const { api, seen } = setup(
      () => new Response(sse, { status: 200, headers: { "Content-Type": "text/event-stream" } }),
    );
    const types: string[] = [];
    for await (const e of api.streamRun({ question: "q", conversation_id: "c" })) types.push(e.type);
    expect(types).toEqual(["run_started", "done"]);
    expect(seen[0].headers.get("Authorization")).toBe("Bearer tok");
    expect(await seen[0].json()).toEqual({ question: "q", conversation_id: "c" });
  });

  it("throws before streaming on HTTP errors", async () => {
    const { api } = setup(() => json(503, { detail: "Agent unavailable" }));
    const run = api.streamRun({ question: "q" });
    await expect(run.next()).rejects.toMatchObject({ status: 503, message: "Agent unavailable" });
  });

  it("posts an approval decision and streams the rest of the run", async () => {
    const sse = 'data: {"type":"approval_decided","seq":2,"decision":"edit","sql":"SELECT 2"}\n\n';
    const { api, seen } = setup(
      () => new Response(sse, { status: 200, headers: { "Content-Type": "text/event-stream" } }),
    );
    const types: string[] = [];
    for await (const e of api.decide("run-1", { action: "edit", sql: "SELECT 2" })) types.push(e.type);
    expect(types).toEqual(["approval_decided"]);
    expect(seen[0].url).toBe("http://api.test/runs/run-1/approval");
    expect(await seen[0].json()).toEqual({ action: "edit", sql: "SELECT 2" });
  });

  it("raises ApiError when the run is not waiting for approval", async () => {
    const { api } = setup(() => json(409, { detail: "Run is not waiting for approval" }));
    await expect(api.decide("r", { action: "approve" }).next()).rejects.toMatchObject({ status: 409 });
  });

  it("creates a conversation", async () => {
    const { api } = setup(() => json(201, { id: "c1" }));
    await expect(api.createConversation()).resolves.toBe("c1");
  });
});

describe("errorMessage", () => {
  it("handles validation errors and empty bodies", () => {
    expect(errorMessage(422, { detail: [{ msg: "field required" }] })).toBe("field required");
    expect(errorMessage(500, undefined)).toBe("Request failed (HTTP 500)");
  });
});
