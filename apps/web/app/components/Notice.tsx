import type { ReactNode } from "react";

import type { NoticeTone } from "@/lib/notices";

const ICONS: Record<NoticeTone, string> = {
  neutral: "M10 9v5M10 6.2v.1M17.5 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0Z",
  warn: "M10 8v3.5M10 14.2v.1M10 3 2.2 16.5h15.6L10 3Z",
  error: "M7.5 7.5l5 5M12.5 7.5l-5 5M17.5 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0Z",
};

/** One shape for everything that is not an answer: what happened, why, and what to do next. Errors are announced. */
export function Notice({ tone, title, children }: { tone: NoticeTone; title: string; children?: ReactNode }) {
  return (
    <div className={`notice ${tone}`} role={tone === "error" ? "alert" : undefined}>
      <svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true">
        <path d={ICONS[tone]} />
      </svg>
      <div>
        <p className="notice-title">{title}</p>
        {children}
      </div>
    </div>
  );
}
