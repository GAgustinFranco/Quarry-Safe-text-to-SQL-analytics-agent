import { loadToken } from "../auth";
import { publicApiUrl } from "../config";
import { createApi } from "./client";

const baseUrl = publicApiUrl();

/** Shared client for the browser: the token is read from session storage on each request. */
export const api = createApi({ getToken: () => loadToken(), ...(baseUrl ? { baseUrl } : {}) });
