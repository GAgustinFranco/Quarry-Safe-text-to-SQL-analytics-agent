"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";

import { clearToken } from "@/lib/auth";
import { toggleTheme } from "@/lib/theme";
import { useAuthed } from "@/lib/useAuthed";

function NavLink({ href, current, children }: { href: string; current: boolean; children: string }) {
  return (
    <Link href={href} aria-current={current ? "page" : undefined}>
      {children}
    </Link>
  );
}

/** Same drawing as app/icon.svg: a Q cut from a square block, its tail split off. */
function Mark() {
  return (
    <svg viewBox="0 0 32 32" width="20" height="20" fill="currentColor" aria-hidden="true">
      <path d="M2 2h28v19l-7-7V9H9v14h5l7 7H2z" />
      <path d="M17 17h4l9 9v4h-4l-9-9z" />
    </svg>
  );
}

/** Both icons are always in the page and CSS shows one, so the right one is there from the first paint. */
function ThemeButton() {
  return (
    <button type="button" className="theme-button" aria-label="Switch theme" title="Switch theme" onClick={toggleTheme}>
      <svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true">
        <g className="sun">
          <circle cx="10" cy="10" r="3.25" />
          <path d="M10 2v2M10 16v2M2 10h2M16 10h2M4.3 4.3l1.5 1.5M14.2 14.2l1.5 1.5M4.3 15.7l1.5-1.5M14.2 5.8l1.5-1.5" />
        </g>
        <path className="moon" d="M16.5 12A7 7 0 0 1 8 3.5 7 7 0 1 0 16.5 12z" />
      </svg>
    </button>
  );
}

export function SiteHeader() {
  const pathname = usePathname();
  const router = useRouter();
  const authed = useAuthed();
  const onLogin = pathname === "/login";

  function signOut() {
    clearToken();
    router.replace("/login"); // leaving the chat page aborts its running stream
  }

  return (
    <header className="site-header">
      <a className="skip-link" href="#main">
        Skip to content
      </a>
      <Link className="brand" href={authed === false ? "/login" : "/"}>
        <Mark />
        <span>Quarry</span>
      </Link>
      <nav aria-label="Main">
        {!onLogin && (
          <NavLink href={authed === false ? "/login" : "/"} current={pathname === "/"}>
            Chat
          </NavLink>
        )}
        <NavLink href="/case-study" current={pathname === "/case-study"}>
          Case study
        </NavLink>
      </nav>
      <ThemeButton />
      {authed === false ? (
        !onLogin && (
          <Link className="session" href="/login">
            Sign in
          </Link>
        )
      ) : (
        // Holds its place while hydrating, so nothing moves once the session is known.
        (authed || !onLogin) && (
          <button type="button" className="session" onClick={signOut} style={authed ? undefined : { visibility: "hidden" }}>
            Sign out
          </button>
        )
      )}
    </header>
  );
}
