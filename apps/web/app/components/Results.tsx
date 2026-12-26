"use client";

import { useRef, useState } from "react";

import { FeedbackButton } from "@/app/components/FeedbackButton";
import { ResultChart } from "@/app/components/ResultChart";
import { type DoneEvent, buildChart, columnFormatter, formatCell, isNumericColumn, toCsv } from "@/lib/results";

/** Rows drawn at first: a full result (1,000 rows by default) makes the page slow for no reader's benefit. */
const FIRST_ROWS = 100;
const LONG_TEXT = 120;

function downloadCsv(done: DoneEvent) {
  // BOM so spreadsheet apps read UTF-8; the text itself is guarded against formula injection.
  const blob = new Blob(["\uFEFF", toCsv(done.columns ?? [], done.rows ?? [])], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `quarry-${done.run_id.slice(0, 8)}.csv`;
  link.click();
  URL.revokeObjectURL(url);
}

function CellText({ value, text }: { value: unknown; text: string }) {
  if (text === "") return <span className="null">empty</span>;
  if (text.length > LONG_TEXT || text.split("\n", 4).length > 3) {
    return (
      <details className="cell">
        <summary>
          <span className="clamp">{text}</span>
          <span className="more">Show more</span>
          <span className="less">Show less</span>
        </summary>
      </details>
    );
  }
  if (text.length > 30) return <div className="cell">{text}</div>;
  const exact = formatCell(value);
  return exact === text ? text : <span title={exact}>{text}</span>;
}

export function DataTable({ columns, rows }: { columns: string[]; rows: unknown[][] }) {
  const [all, setAll] = useState(false);
  const region = useRef<HTMLDivElement>(null);
  const numeric = columns.map((_, i) => isNumericColumn(rows, i));
  const format = columns.map((c, i) => columnFormatter(c, rows, i));
  const shown = all ? rows : rows.slice(0, FIRST_ROWS);

  function showAll() {
    setAll(true);
    region.current?.focus({ preventScroll: true }); // the button goes away
  }

  return (
    <>
      {/* Focusable, so the keyboard can scroll it. */}
      <div ref={region} className="table-wrap" role="region" aria-label="Result table" tabIndex={0}>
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
            {shown.map((row, r) => (
              <tr key={r}>
                {row.map((cell, i) => (
                  <td key={i} className={[numeric[i] && "num", (cell ?? null) === null && "null"].filter(Boolean).join(" ") || undefined}>
                    <CellText value={cell} text={format[i](cell)} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {shown.length < rows.length && (
        <div className="row">
          <button type="button" onClick={showAll}>
            Show all {rows.length.toLocaleString("en-US")} rows
          </button>
          <span className="muted small">Showing the first {FIRST_ROWS}.</span>
        </div>
      )}
    </>
  );
}

function rowSummary(done: DoneEvent, count: number): string {
  const rows = `${count.toLocaleString("en-US")} ${count === 1 ? "row" : "rows"}`;
  if (!done.truncated) return rows;
  return done.truncated === "size_limit"
    ? `First ${rows}; the rest is over the size limit`
    : `First ${rows}; the query returned more`;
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
        {done.truncated
          ? "The result is too large to show. Ask for fewer columns or shorter text."
          : "The query ran successfully but returned no rows. Try widening the filters or the date range."}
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
        <span className="count muted small">{rowSummary(done, done.row_count ?? rows.length)}</span>
        <FeedbackButton
          className="push"
          labels={{ idle: "Export CSV", done: "Exported", failed: "Couldn't export" }}
          action={() => downloadCsv(done)}
        />
      </div>
      {chart && view === "chart" ? <ResultChart model={chart} /> : <DataTable columns={columns} rows={rows} />}
    </div>
  );
}
