const KEY = "quarry.session";

interface Session {
  token: string;
  expiresAt: number;
}

export interface KeyValueStore {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

function browserStore(): KeyValueStore | null {
  return typeof window === "undefined" ? null : window.sessionStorage;
}

/** Keep the access token for this tab only, until it expires. */
export function saveToken(
  token: string,
  expiresInSeconds: number,
  store = browserStore(),
  now = Date.now(),
): void {
  const session: Session = { token, expiresAt: now + expiresInSeconds * 1000 };
  store?.setItem(KEY, JSON.stringify(session));
}

/** The stored token, or null when missing, malformed or expired. */
export function loadToken(store = browserStore(), now = Date.now()): string | null {
  const raw = store?.getItem(KEY);
  if (!raw) return null;
  try {
    const session = JSON.parse(raw) as Partial<Session>;
    if (typeof session.token === "string" && typeof session.expiresAt === "number" && session.expiresAt > now) {
      return session.token;
    }
  } catch {
    // fall through: drop the bad value
  }
  store?.removeItem(KEY);
  return null;
}

export function clearToken(store = browserStore()): void {
  store?.removeItem(KEY);
}
