const DEFAULT_API_URL = "http://localhost:8000";

/** Base URL of the Quarry API (server side, used by the `/api` rewrite), without a trailing slash. */
export function apiBaseUrl(value: string | undefined = process.env.QUARRY_API_URL): string {
  const url = value?.trim() || DEFAULT_API_URL;
  return url.replace(/\/+$/, "");
}
