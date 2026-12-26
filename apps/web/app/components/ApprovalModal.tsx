"use client";

import { useEffect, useId, useRef, useState } from "react";

import { SqlEditor } from "@/app/components/Sql";
import type { ApprovalDecision } from "@/lib/api/client";
import { overThreshold } from "@/lib/notices";
import type { ApprovalRequiredEvent } from "@/lib/results";

const whole = (n: number) => Math.round(n).toLocaleString("en-US");

/**
 * Human approval of a query whose EXPLAIN cost is above the threshold: approve it, reject it, or edit
 * the SQL (the API validates edited SQL again before it can run).
 *
 * It stays mounted while closed, so the draft survives "Decide later" and the CSS transition can turn
 * around at any point. The native dialog makes the page inert, traps the focus and handles Escape.
 */
export function ApprovalModal({
  request,
  open,
  onDecide,
  onClose,
}: {
  request: ApprovalRequiredEvent;
  open: boolean;
  onDecide: (decision: ApprovalDecision) => void;
  /** Closed without a decision, by the button or by Escape. */
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const id = useId();
  const [sql, setSql] = useState(request.sql);
  const edited = sql.trim() !== request.sql.trim();
  const { cost, threshold } = request;

  useEffect(() => {
    const dialog = ref.current;
    if (!dialog || dialog.open === open) return;
    if (!open) return dialog.close();
    dialog.showModal();
    // Not a button or the editor: the dialog can open while the user types, and a stray Enter must not
    // approve anything.
    title.current?.focus();
  }, [open]);

  function decide(decision: ApprovalDecision) {
    ref.current?.close(); // first, so the page is no longer inert and can take the focus
    onDecide(decision);
  }

  /** Changes the state at once: the `close` event arrives late, and a click on "Review query" before it would be lost. */
  function later() {
    ref.current?.close();
    onClose();
  }

  return (
    <dialog
      ref={ref}
      className="modal"
      aria-labelledby={`${id}-title`}
      aria-describedby={`${id}-why`}
      onCancel={(e) => (e.preventDefault(), later())}
      // Only for a close that skipped `cancel`, which browsers allow. It is late: the dialog may be open again.
      onClose={() => open && !ref.current?.open && onClose()}
    >
      <div className="modal-body">
        <h2 ref={title} id={`${id}-title`} tabIndex={-1}>
          Approve this query?
        </h2>
        <p id={`${id}-why`}>
          It has not run yet. Its estimated cost is <strong>{overThreshold(cost, threshold)}</strong>.
        </p>

        <dl className="cost">
          <dt>Estimated cost</dt>
          <dd>{whole(cost)}</dd>
          <dd className="bar over" aria-hidden="true">
            <span style={{ width: `${(threshold / cost) * 100}%` }} />
          </dd>
          <dt>Approval threshold</dt>
          <dd>{whole(threshold)}</dd>
          <dd className="bar" aria-hidden="true">
            <span style={{ width: `${(threshold / cost) * 100}%` }} />
          </dd>
        </dl>
        <p className="muted small">PostgreSQL planner units: good for comparing queries, not seconds or money.</p>

        <div className="modal-sql">
          <span className="small">
            <strong>SQL</strong> <span className="muted">(you can edit it)</span>
          </span>
          {edited && (
            <button type="button" onClick={() => setSql(request.sql)}>
              Reset
            </button>
          )}
        </div>
        <SqlEditor value={sql} onChange={setSql} label="SQL to approve" describedBy={`${id}-edit`} />

        <dl className="choices">
          <dt>Approve</dt>
          <dd id={`${id}-approve`}>Runs it, read-only. It can be slow, and stops at the time limit.</dd>
          <dt>Edit</dt>
          <dd id={`${id}-edit`}>Your SQL goes through the safety check again, but its cost is not estimated again.</dd>
          <dt>Reject</dt>
          <dd id={`${id}-reject`}>It never runs, and this question ends without an answer.</dd>
          <dt>Decide later</dt>
          <dd id={`${id}-later`}>It waits in the chat, with your changes, until you leave this page.</dd>
        </dl>
      </div>

      <div className="modal-actions">
        {/* One button for both, so it keeps the focus when the label changes. */}
        <button
          type="submit"
          disabled={!sql.trim()}
          aria-describedby={edited ? `${id}-edit` : `${id}-approve`}
          onClick={() => decide(edited ? { action: "edit", sql } : { action: "approve" })}
        >
          {edited ? "Run edited SQL" : "Approve and run"}
        </button>
        <button type="button" className="danger" aria-describedby={`${id}-reject`} onClick={() => decide({ action: "reject" })}>
          Reject
        </button>
        <button type="button" className="push" aria-describedby={`${id}-later`} onClick={later}>
          Decide later
        </button>
      </div>
    </dialog>
  );
}
