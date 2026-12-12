"use client";

import { useEffect, useRef, useState } from "react";

import type { ApprovalDecision } from "@/lib/api/client";
import type { ApprovalRequiredEvent } from "@/lib/results";

/**
 * Human approval of a query whose EXPLAIN cost is above the threshold: approve it, reject it, or edit
 * the SQL (the API validates edited SQL again before it can run).
 */
export function ApprovalModal({
  request,
  busy,
  onDecide,
  onClose,
}: {
  request: ApprovalRequiredEvent;
  busy: boolean;
  onDecide: (decision: ApprovalDecision) => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [sql, setSql] = useState(request.sql);
  const edited = sql.trim() !== request.sql.trim();

  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
    return () => dialog?.close();
  }, []);

  return (
    <dialog ref={ref} className="modal" aria-labelledby="approval-title" onCancel={onClose}>
      <h2 id="approval-title">Approve this query?</h2>
      <p className="muted">
        Its estimated cost ({request.cost.toLocaleString("en-US")}) is above the approval threshold (
        {request.threshold.toLocaleString("en-US")}). Review the SQL, edit it to make it cheaper, or reject it.
      </p>
      <textarea
        className="sql-editor"
        value={sql}
        onChange={(e) => setSql(e.target.value)}
        rows={Math.min(14, Math.max(5, sql.split("\n").length + 1))}
        spellCheck={false}
        aria-label="SQL to approve"
        disabled={busy}
      />
      <div className="row">
        {edited ? (
          <button type="submit" disabled={busy || !sql.trim()} onClick={() => onDecide({ action: "edit", sql })}>
            Run edited SQL
          </button>
        ) : (
          <button type="submit" disabled={busy} onClick={() => onDecide({ action: "approve" })}>
            Approve and run
          </button>
        )}
        <button type="button" className="danger" disabled={busy} onClick={() => onDecide({ action: "reject" })}>
          Reject
        </button>
        {edited && (
          <button type="button" disabled={busy} onClick={() => setSql(request.sql)}>
            Reset
          </button>
        )}
        <button type="button" className="push" disabled={busy} onClick={onClose}>
          Decide later
        </button>
      </div>
    </dialog>
  );
}
