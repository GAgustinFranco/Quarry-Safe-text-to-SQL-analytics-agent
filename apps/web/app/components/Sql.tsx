"use client";

import { type KeyboardEvent, useId, useState } from "react";

import { FeedbackButton } from "@/app/components/FeedbackButton";
import { highlightSql } from "@/lib/sql";

const MAX_QUESTION = 2000;

/** SQL with coloured parts. React renders every part as text, never as HTML. */
export function SqlCode({ sql }: { sql: string }) {
  return (
    <code>
      {highlightSql(sql).map((part, i) => (part.kind === "plain" ? part.text : <span key={i} className={`sql-${part.kind}`}>{part.text}</span>))}
    </code>
  );
}

async function copy(text: string) {
  // Missing on pages served without HTTPS.
  if (!navigator.clipboard) throw new Error("Clipboard not available");
  await navigator.clipboard.writeText(text);
}

/** Editor with coloured SQL: a transparent textarea over a coloured copy, which gives it its height. */
export function SqlEditor({
  value,
  onChange,
  label,
  describedBy,
  invalid,
  autoFocus,
  onKeyDown,
}: {
  value: string;
  onChange: (sql: string) => void;
  label: string;
  describedBy: string;
  invalid?: boolean;
  autoFocus?: boolean;
  onKeyDown?: (e: KeyboardEvent) => void;
}) {
  return (
    <div className="sql-live">
      <pre className="sql" aria-hidden="true">
        <SqlCode sql={value} />
        {"\n"}
      </pre>
      <textarea
        autoFocus={autoFocus}
        className="sql"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={onKeyDown}
        spellCheck={false}
        autoCapitalize="off"
        autoCorrect="off"
        aria-label={label}
        aria-describedby={describedBy}
        aria-invalid={invalid}
      />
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
  const [cancelled, setCancelled] = useState(false);
  const [draft, setDraft] = useState(sql);
  const hint = useId();
  const length = rerunQuestion(draft).length;
  const tooLong = length > MAX_QUESTION;
  const canRun = !disabled && draft.trim() !== "" && !tooLong;

  function edit() {
    setCancelled(false);
    setEditing(true);
  }

  /** Closing keeps the draft: Escape must not throw away work. Reset is the way back to the original. */
  function cancel() {
    setCancelled(true);
    setEditing(false);
  }

  function rerun() {
    if (!canRun) return;
    setCancelled(false);
    setEditing(false);
    onRerun(draft);
  }

  function onKeyDown(e: KeyboardEvent) {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "Escape") {
      e.preventDefault();
      cancel();
    } else if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      rerun();
    }
  }

  if (!editing) {
    return (
      <div className="sql-panel">
        <pre className="sql">
          <SqlCode sql={sql} />
        </pre>
        <div className="row">
          <FeedbackButton labels={{ idle: "Copy SQL", done: "Copied", failed: "Couldn't copy" }} action={() => copy(sql)} />
          {/* After Cancel this button mounts again and takes the focus back from the editor. */}
          <button type="button" autoFocus={cancelled} onClick={edit} disabled={disabled}>
            Edit &amp; re-run
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="sql-panel">
      <SqlEditor autoFocus value={draft} onChange={setDraft} onKeyDown={onKeyDown} label="SQL editor" describedBy={hint} invalid={tooLong} />
      {tooLong && (
        <p className="error small" role="alert">
          The query is {(length - MAX_QUESTION).toLocaleString("en-US")} characters too long to re-run.
        </p>
      )}
      <div className="row">
        <button type="submit" onClick={rerun} disabled={!canRun}>
          Re-run
        </button>
        <button type="button" onClick={cancel}>
          Cancel
        </button>
        {draft !== sql && (
          <button type="button" onClick={() => setDraft(sql)}>
            Reset
          </button>
        )}
        <span id={hint} className="muted small">
          Runs as a new question through the same safety checks.
          <span className="keys"> Ctrl+Enter to re-run, Esc to close.</span>
        </span>
      </div>
    </div>
  );
}
