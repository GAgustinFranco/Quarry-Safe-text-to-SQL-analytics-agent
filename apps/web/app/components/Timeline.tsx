"use client";

import { type MouseEvent, useState } from "react";

import { SqlCode } from "@/app/components/Sql";
import type { Step } from "@/lib/timeline";

/**
 * Agent steps: open while the run is live, then folded into one line. A run that did not end well stays
 * open, because the steps explain why. Once the user opens or closes the list, their choice wins.
 */
export function Timeline({
  steps,
  running,
  activity,
  retries,
  failed,
}: {
  steps: Step[];
  running: boolean;
  activity: string;
  retries: number;
  failed: boolean;
}) {
  const [choice, setChoice] = useState<boolean | null>(null);
  const open = choice ?? (running || failed);

  function toggle(e: MouseEvent) {
    e.preventDefault(); // React owns `open`
    setChoice(!open);
  }

  if (!running && steps.length === 0) return null;
  return (
    <details className={running ? "steps live" : "steps"} open={open}>
      <summary onClick={toggle}>
        {running ? `${activity}…` : `How it got here: ${count(steps.length, "step", "steps")}`}
        {!running && retries > 0 && `, ${count(retries, "retry", "retries")}`}
      </summary>
      <ol className="timeline">
        {steps.map((step) => (
          <li key={step.seq} className={`step ${step.tone}`}>
            <div className="step-title">{step.title}</div>
            {step.detail && <div className="step-detail">{step.detail}</div>}
            {step.tables && step.tables.length > 0 && (
              <ul className="tables">
                {step.tables.map((t) => (
                  <li key={t}>
                    <code>{t}</code>
                  </li>
                ))}
              </ul>
            )}
            {step.sql && (
              <pre className="sql">
                <SqlCode sql={step.sql} />
              </pre>
            )}
          </li>
        ))}
      </ol>
    </details>
  );
}

function count(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}
