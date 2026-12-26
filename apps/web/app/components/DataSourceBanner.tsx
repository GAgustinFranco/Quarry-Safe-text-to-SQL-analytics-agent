import { Notice } from "@/app/components/Notice";
import type { DataSource } from "@/lib/api/client";

/** Tells which database the agent queries when it is not the demo one, or when its read-only check needs attention. */
export function DataSourceBanner({ source }: { source: DataSource | null }) {
  if (!source || (source.kind === "demo" && source.read_only && source.warnings.length === 0)) return null;
  const unsafe = !source.read_only;
  const problems = [...source.failures, ...source.warnings];
  const tables = source.allowed_tables;
  return (
    <Notice
      tone={unsafe ? "error" : problems.length > 0 ? "warn" : "neutral"}
      title={
        unsafe
          ? `Questions are off: the role for "${source.database}" is not read-only`
          : `Connected to ${source.kind === "external" ? "your own" : "the demo"} database "${source.database}"`
      }
    >
      <p className="muted">
        {unsafe ? "The agent only runs with a role that cannot change data." : "The agent's role was checked: it can only read."}
      </p>
      {problems.length > 0 && (
        <ul>
          {problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
      {tables.length > 0 && (
        <details>
          <summary>
            {tables.length === 1 ? "1 table" : `${tables.length} tables`} the agent can read
          </summary>
          <p className="muted">{tables.join(", ")}</p>
        </details>
      )}
    </Notice>
  );
}
