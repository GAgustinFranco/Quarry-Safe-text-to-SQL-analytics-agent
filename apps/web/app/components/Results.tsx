"use client";

import { useState } from "react";

import { ResultChart } from "@/app/components/ResultChart";
import { type DoneEvent, buildChart, formatCell, isNumericColumn, toCsv } from "@/lib/results";

const MAX_QUESTION = 2000;

function downloadCsv(done: DoneEvent) {
  // BOM so spreadsheet apps read UTF-8; the text itself is guarded against formula injection.
  const blob = new Blob(["﻿", toCsv(done.columns ?? [], done.rows ?? [])], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `quarry-${done.run_id.slice(0, 8)}.csv`;
  link.click();
  URL.revokeObjectURL(url);
}

export function DataTable({ columns, rows }: { columns: string[]; rows: unknown[][] }) {
  const numeric = columns.map((_, i) => isNumericColumn(rows, i));
  return (
    <div className="table-wrap">
      <table className="data">
        <thead>
          <tr>
            {columns.map((c, i) => (
              <th key={i} className={numeric[i] ? "num" : undefined} scope="col">
                {c}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, r) => (
            <tr key={r}>
              {row.map((cell, i) => (
                <td key={i} className={[numeric[i] && "num", cell === null && "null"].filter(Boolean).join(" ") || undefined}>
                  {formatCell(cell)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * SQL viewer with an editor. Re-running sends the edited SQL as a follow-up question, so it goes
 * through the whole agent path again (validator, cost gate, read-only executor), never around it.
 */
export function SqlPanel({
  sql,
  disabled,
  onRerun,
  rerunQuestion,
}: {
  sql: string;
  disabled: boolean;
  onRerun: (sql: string) => void;
  rerunQuestion: (sql: string) => string;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(sql);
  const tooLong = rerunQuestion(draft).length > MAX_QUESTION;

  if (!editing) {
    return (
      <div className="sql-panel">
        <pre className="sql">
          <code>{sql}</code>
        </pre>
        <div className="row">
          <button type="button" onClick={() => navigator.clipboard?.writeText(sql)}>
            Copy SQL
          </button>
          <button type="button" onClick={() => (setDraft(sql), setEditing(true))} disabled={disabled}>
            Edit &amp; re-run
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="sql-panel">
      <textarea
        className="sql-editor"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        rows={Math.min(14, Math.max(4, draft.split("\n").length + 1))}
        spellCheck={false}
        aria-label="SQL editor"
      />
      {tooLong && <p className="error">The query is too long to re-run (max {MAX_QUESTION} characters).</p>}
      <div className="row">
        <button
          type="submit"
          onClick={() => (setEditing(false), onRerun(draft))}
          disabled={disabled || !draft.trim() || tooLong}
        >
          Re-run
        </button>
        <button type="button" onClick={() => setEditing(false)}>
          Cancel
        </button>
        <span className="muted small">Runs as a new question through the same safety checks.</span>
      </div>
    </div>
  );
}

/** Result of an answered run: chart from the spec, data table, CSV export; or the empty state. */
export function Results({ done }: { done: DoneEvent }) {
  const columns = done.columns ?? [];
  const rows = done.rows ?? [];
  const [view, setView] = useState<"chart" | "table">("chart");
  const chart = buildChart(done.chart, columns, rows);

  if (rows.length === 0) {
    return (
      <p className="empty" role="status">
        The query ran successfully but returned no rows. Try widening the filters or the date range.
      </p>
    );
  }

  return (
    <div className="results">
      <div className="row toolbar">
        {chart && (
          <div className="segmented" role="group" aria-label="Result view">
            <button type="button" aria-pressed={view === "chart"} onClick={() => setView("chart")}>
              Chart
            </button>
            <button type="button" aria-pressed={view === "table"} onClick={() => setView("table")}>
              Table
            </button>
          </div>
        )}
        <span className="muted small">
          {done.row_count ?? rows.length} rows
          {done.truncated && ` · truncated (${done.truncated})`}
        </span>
        <button type="button" className="push" onClick={() => downloadCsv(done)}>
          Export CSV
        </button>
      </div>
      {chart && view === "chart" ? <ResultChart model={chart} /> : <DataTable columns={columns} rows={rows} />}
    </div>
  );
}
