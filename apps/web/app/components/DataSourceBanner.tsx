"use client";

import { useEffect, useState } from "react";

import { api } from "@/lib/api/browser";
import type { DataSource } from "@/lib/api/client";

/** Warns when the agent queries a bring-your-own database, or when its role failed the read-only check. */
export function DataSourceBanner() {
  const [source, setSource] = useState<DataSource | null>(null);

  useEffect(() => {
    let active = true;
    api
      .datasource()
      .then((s) => active && setSource(s))
      .catch(() => undefined); // the banner is informational; run errors surface in the chat
    return () => {
      active = false;
    };
  }, []);

  if (!source || (source.kind === "demo" && source.read_only && source.warnings.length === 0)) return null;
  const unsafe = !source.read_only;
  return (
    <aside className={unsafe ? "datasource unsafe" : "datasource"} role={unsafe ? "alert" : "status"}>
      <strong>
        {unsafe
          ? `Agent disabled: the role for "${source.database}" is not read-only.`
          : source.kind === "external"
            ? `Connected to your own database "${source.database}" (read-only role verified).`
            : `Demo database "${source.database}" (read-only role verified).`}
      </strong>{" "}
      <span className="muted">Tables: {source.allowed_tables.join(", ")}</span>
      <ul>
        {source.failures.map((f) => (
          <li key={f} className="error">
            {f}
          </li>
        ))}
        {source.warnings.map((w) => (
          <li key={w}>{w}</li>
        ))}
      </ul>
    </aside>
  );
}
