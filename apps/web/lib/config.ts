const DEFAULT_API_URL = "http://localhost:8000";

/** Base URL of the Quarry API (server side, used by the `/api` rewrite), without a trailing slash. */
export function apiBaseUrl(value: string | undefined = process.env.QUARRY_API_URL): string {
  const url = value?.trim() || DEFAULT_API_URL;
  return url.replace(/\/+$/, "");
}

/**
 * Public API URL the browser calls directly (CORS), inlined at build time; `undefined` keeps the
 * same-origin `/api` rewrite. Set on hosts whose proxy cuts long SSE streams (Vercel).
 */
export function publicApiUrl(value: string | undefined = process.env.NEXT_PUBLIC_API_URL): string | undefined {
  const url = value?.trim().replace(/\/+$/, "");
  return url || undefined;
}
