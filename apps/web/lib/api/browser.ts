import { loadToken } from "../auth";
import { createApi } from "./client";

/** Shared client for the browser: the token is read from session storage on each request. */
export const api = createApi({ getToken: () => loadToken() });
