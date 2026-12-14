# ADR 0005: Web on Vercel, browser calls the API directly

- Status: accepted (post-T23 deploy); replaces the T23 choice of hosting the web app on Render
- Date: 2026-12-14

## Context

T23 put both services on Render's free plan. The web app proxied the API through a Next.js
`/api` rewrite, so the browser stayed same-origin and the API needed no CORS. Vercel was ruled
out because its proxy caps requests to external destinations at about 30 s, and an agent run
with repairs and the SSE answer stream can take longer.

Two free Render services both sleep after 15 idle minutes. The first visit then waits for the web
container and the API to cold start one after the other. The web app is static apart from that
proxy.

Options considered: (a) web on Vercel, browser calls the Render API directly with CORS;
(b) web on Vercel keeping the rewrite (streams cut at ~30 s); (c) both on Render (T23).

## Decision

Option (a). The web app is built on Vercel with `NEXT_PUBLIC_API_URL` set to the Render API, and
the browser sends requests, including `POST /runs` and its SSE stream, straight to the API. The
API allows exactly the origins in `CORS_ORIGINS`: no wildcard, no credentials (auth is a Bearer
token in `sessionStorage`, not a cookie). With `NEXT_PUBLIC_API_URL` unset the `/api` rewrite
still works, so local dev and the Docker images are unchanged.

## Consequences

- The site loads from Vercel's CDN without a cold start; only the API sleeps. No proxy hop, and
  no time limit on the stream beyond the API's own timeouts.
- One more security setting to maintain: a wrong `CORS_ORIGINS` blocks the site, and Vercel
  preview URLs are not allowed unless added. Anything other than an exact origin is refused,
  which keeps random sites from calling the API with a user's token. A stolen token could still
  be used from a script, as before; CORS only constrains browsers.
- `NEXT_PUBLIC_API_URL` is inlined at build time: changing the API URL needs a Vercel redeploy.
- Vercel Hobby is for personal, non-commercial use, which fits a portfolio demo.
