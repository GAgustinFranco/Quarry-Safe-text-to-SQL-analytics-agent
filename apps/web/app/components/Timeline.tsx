import type { Step } from "@/lib/timeline";

/** Live list of agent steps: schema used, SQL drafts and repairs, validation, execution. */
export function Timeline({ steps, running }: { steps: Step[]; running: boolean }) {
  return (
    <ol className="timeline" aria-live="polite">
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
              <code>{step.sql}</code>
            </pre>
          )}
        </li>
      ))}
      {running && <li className="step pending">Working…</li>}
    </ol>
  );
}
