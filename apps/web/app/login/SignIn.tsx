"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useState } from "react";

import { api } from "@/lib/api/browser";
import { saveToken } from "@/lib/auth";
import { type Account, DEMO_ACCOUNT, type LoginFailure, loginFailure } from "@/lib/login";

/** Past this many seconds, the free-tier API is most likely waking up. */
const SLOW_AFTER = 3;

export function SignIn() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [ownOpen, setOwnOpen] = useState(false);
  const [pending, setPending] = useState<Account | null>(null);
  const [failure, setFailure] = useState<LoginFailure | null>(null);
  // Seconds since the attempt started or failed: drives the "server is starting" text and the 429 countdown.
  const [seconds, setSeconds] = useState(0);

  const wait = failure ? Math.max(0, failure.retryAfter - seconds) : 0;
  const blocked = pending !== null || wait > 0;

  // Wake the API while the visitor reads, so the demo opens sooner.
  useEffect(() => {
    void api.wake();
  }, []);

  useEffect(() => {
    if (!blocked) return;
    const start = Date.now();
    const timer = setInterval(() => setSeconds(Math.floor((Date.now() - start) / 1000)), 250);
    return () => clearInterval(timer);
  }, [blocked, pending]);

  async function signIn(e: FormEvent, account: Account) {
    e.preventDefault();
    if (blocked) return;
    setPending(account);
    setFailure(null);
    setSeconds(0);
    const credentials = account === "demo" ? DEMO_ACCOUNT : { email, password };
    try {
      const { access_token, expires_in } = await api.login(credentials.email, credentials.password);
      saveToken(access_token, expires_in);
      router.replace("/");
    } catch (err) {
      const problem = loginFailure(err, account);
      if (problem.noAccount) setOwnOpen(true);
      setFailure(problem);
      setSeconds(0);
      setPending(null);
    }
  }

  /** The button that was pressed says what is happening. */
  function label(account: Account, idle: string, busy: string) {
    if (pending === account) return busy;
    return wait > 0 ? `Try again in ${wait} s` : idle;
  }

  /** One line under each button: a hint, the progress or the problem. */
  function status(account: Account, hint?: string) {
    if (failure?.account === account) {
      return (
        <p className="error small" role="alert">
          {failure.message}
        </p>
      );
    }
    const slow = pending === account && seconds >= SLOW_AFTER;
    return (
      <p className="muted small" role="status">
        {slow ? (
          <>
            The server was asleep and is starting. This takes about a minute, and then you go straight in.{" "}
            <span className="elapsed" aria-hidden="true">
              {seconds} s
            </span>
          </>
        ) : (
          hint
        )}
      </p>
    );
  }

  return (
    <div className="sign-in">
      <form onSubmit={(e) => void signIn(e, "demo")}>
        <button type="submit" className="large" disabled={blocked}>
          {label("demo", "Try the demo", "Opening the demo…")}
        </button>
        {status("demo", "No sign-up. If the server is asleep, the first start takes about a minute.")}
      </form>

      <details open={ownOpen} onToggle={(e) => setOwnOpen(e.currentTarget.open)}>
        <summary>Sign in with your own account</summary>
        <form onSubmit={(e) => void signIn(e, "own")}>
          <label>
            Email
            <input
              type="email"
              name="email"
              autoComplete="username"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
          </label>
          <label>
            Password
            <input
              type="password"
              name="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </label>
          <button type="submit" disabled={blocked}>
            {label("own", "Sign in", "Signing in…")}
          </button>
          {status("own")}
        </form>
      </details>
    </div>
  );
}
