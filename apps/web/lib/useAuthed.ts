import { useSyncExternalStore } from "react";

import { loadToken } from "./auth";

const subscribeNever = () => () => {};
const hasToken = () => loadToken() !== null;

/** Whether a valid token is stored; null while rendering on the server and hydrating. Re-read on every render. */
export function useAuthed(): boolean | null {
  return useSyncExternalStore(subscribeNever, hasToken, () => null);
}
