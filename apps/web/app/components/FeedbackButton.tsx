"use client";

import { useEffect, useRef, useState } from "react";

type State = "idle" | "done" | "failed";

/** Button that reports its result in place for two seconds, and to screen readers. */
export function FeedbackButton({
  labels,
  action,
  className = "",
}: {
  labels: Record<State, string>;
  action: () => void | Promise<void>;
  className?: string;
}) {
  const [state, setState] = useState<State>("idle");
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  async function run() {
    let result: State = "done";
    try {
      await action();
    } catch {
      result = "failed";
    }
    setState(result);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setState("idle"), 2000);
  }

  return (
    <>
      <button type="button" className={`feedback ${state} ${className}`} onClick={() => void run()}>
        {/* All labels share one grid cell, so the button keeps the width of the longest. */}
        {(["idle", "done", "failed"] as const).map((s) => (
          <span key={s} hidden={s !== state}>
            {labels[s]}
          </span>
        ))}
      </button>
      <span className="visually-hidden" role="status">
        {state === "idle" ? "" : labels[state]}
      </span>
    </>
  );
}
