import createClient from "openapi-fetch";

import { type AgentEvent, readEventStream } from "./events";
import type { components, paths } from "./schema";

/**
 * Default base: the Next.js rewrite in `next.config.ts` (same origin, no CORS). `NEXT_PUBLIC_API_URL`
 * replaces it with a direct, cross-origin URL (`lib/api/browser.ts`).
 */
export const API_PREFIX = "/api";

export type RunRequest = components["schemas"]["RunRequest"];
export type TokenResponse = components["schemas"]["TokenResponse"];
export type ApprovalDecision = components["schemas"]["ApprovalDecision"];
export type DataSource = components["schemas"]["DataSourceResponse"];

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** Human-readable message from a FastAPI error body (`detail` is a string or validation errors). */
export function errorMessage(status: number, body: unknown): string {
  const detail = (body as { detail?: unknown } | undefined)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const msgs = detail.map((d) => (d as { msg?: unknown }).msg).filter((m) => typeof m === "string");
    if (msgs.length) return msgs.join("; ");
  }
  return `Request failed (HTTP ${status})`;
}

export interface ApiOptions {
  getToken: () => string | null;
  baseUrl?: string;
  fetch?: typeof globalThis.fetch;
}

/** Typed Quarry API client built on the paths generated from OpenAPI (`npm run openapi`). */
export function createApi({ getToken, baseUrl = API_PREFIX, fetch }: ApiOptions) {
  const client = createClient<paths>({ baseUrl, ...(fetch ? { fetch } : {}) });
  client.use({
    onRequest({ request }) {
      const token = getToken();
      if (token) request.headers.set("Authorization", `Bearer ${token}`);
      return request;
    },
  });

  return {
    /** Start a sleeping free-tier API early. Best effort: a failure here shows up when signing in. */
    async wake(): Promise<void> {
      await client.GET("/health").catch(() => undefined);
    },

    async login(email: string, password: string): Promise<TokenResponse> {
      const { data, error, response } = await client.POST("/auth/token", { body: { email, password } });
      if (!data) throw new ApiError(response.status, errorMessage(response.status, error));
      return data;
    },

    /** The analytics database the agent queries, with its safety warnings. */
    async datasource(): Promise<DataSource> {
      const { data, error, response } = await client.GET("/datasource");
      if (!data) throw new ApiError(response.status, errorMessage(response.status, error));
      return data;
    },

    async createConversation(): Promise<string> {
      const { data, error, response } = await client.POST("/conversations");
      if (!data) throw new ApiError(response.status, errorMessage(response.status, error));
      return data.id;
    },

    /** Start a run and yield its events as they arrive. HTTP errors before the stream throw ApiError. */
    async *streamRun(body: RunRequest, signal?: AbortSignal): AsyncGenerator<AgentEvent> {
      const { data, error, response } = await client.POST("/runs", { body, parseAs: "stream", signal });
      if (!response.ok || !data) throw new ApiError(response.status, errorMessage(response.status, error));
      yield* readEventStream(data);
    },

    /** Approve, reject or edit a run paused for approval and yield the rest of its events. */
    async *decide(runId: string, body: ApprovalDecision, signal?: AbortSignal): AsyncGenerator<AgentEvent> {
      const { data, error, response } = await client.POST("/runs/{run_id}/approval", {
        params: { path: { run_id: runId } },
        body,
        parseAs: "stream",
        signal,
      });
      if (!response.ok || !data) throw new ApiError(response.status, errorMessage(response.status, error));
      yield* readEventStream(data);
    },
  };
}

export type QuarryApi = ReturnType<typeof createApi>;
