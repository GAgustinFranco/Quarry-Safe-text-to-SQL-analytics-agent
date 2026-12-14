"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { ApprovalModal } from "@/app/components/ApprovalModal";
import { DataSourceBanner } from "@/app/components/DataSourceBanner";
import { Results, SqlPanel } from "@/app/components/Results";
import { Timeline } from "@/app/components/Timeline";
import { api } from "@/lib/api/browser";
import { ApiError, type ApprovalDecision } from "@/lib/api/client";
import type { AgentEvent } from "@/lib/api/events";
import { clearToken, loadToken } from "@/lib/auth";
import { lastDone, maxSeq, pendingApproval, rerunQuestion, runError, shiftSeq } from "@/lib/results";
import { buildTimeline, retryCount, statusLabel } from "@/lib/timeline";

interface Turn {
  id: number;
  question: string;
  events: AgentEvent[];
  running: boolean;
  error?: string;
}

const FAILED = new Set(["blocked", "failed", "error", "rejected"]);

function Outcome({
  turn,
  busy,
  onReview,
  onRerun,
}: {
  turn: Turn;
  busy: boolean;
  onReview: () => void;
  onRerun: (sql: string) => void;
}) {
  const done = lastDone(turn.events);
  if (turn.error) return <p className="error" role="alert">{turn.error}</p>;
  if (!done) {
    const failure = turn.running ? undefined : runError(turn.events);
    return failure ? <p className="error" role="alert">{failure.message}</p> : null;
  }
  const text = done.summary ?? done.clarification;
  const retries = retryCount(turn.events);
  const failed = FAILED.has(done.status);
  return (
    <div className={`outcome ${done.status}`}>
      <div>
        <strong>{statusLabel(done.status)}</strong>
        {retries > 0 && <span className="muted"> · {retries} {retries === 1 ? "retry" : "retries"}</span>}
      </div>
      {text && <p>{text}</p>}
      {failed && (
        <p className="error" role="alert">
          {done.error ?? (done.status === "rejected" ? "The query was rejected; nothing was run." : "The run did not complete.")}
        </p>
      )}
      {done.status === "awaiting_approval" && (
        <div className="row">
          <button type="submit" onClick={onReview} disabled={busy}>
            Review query
          </button>
          <span className="muted small">This query needs your approval before it runs.</span>
        </div>
      )}
      {done.status === "answered" && <Results done={done} />}
      {done.sql && done.status !== "awaiting_approval" && (
        <details className="sql-details" open={failed}>
          <summary>SQL</summary>
          <SqlPanel key={done.run_id} sql={done.sql} disabled={busy} onRerun={onRerun} rerunQuestion={rerunQuestion} />
        </details>
      )}
    </div>
  );
}

const subscribeNever = () => () => {};
const hasToken = () => loadToken() !== null;

export default function ChatPage() {
  const router = useRouter();
  // null while rendering on the server / hydrating; then whether a valid token is stored.
  const authed = useSyncExternalStore(subscribeNever, hasToken, () => null);
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [reviewing, setReviewing] = useState<number | null>(null);
  const conversationId = useRef<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  const running = turns.some((t) => t.running);
  const reviewTurn = turns.find((t) => t.id === reviewing);
  const approval = reviewTurn ? pendingApproval(reviewTurn.events) : undefined;

  useEffect(() => {
    if (authed === false) router.replace("/login");
  }, [authed, router]);

  useEffect(() => () => abort.current?.abort(), []);

  function update(id: number, change: (turn: Turn) => Turn) {
    setTurns((all) => all.map((t) => (t.id === id ? change(t) : t)));
  }

  function signOut() {
    abort.current?.abort();
    clearToken();
    router.replace("/login");
  }

  function newConversation() {
    abort.current?.abort();
    conversationId.current = null;
    setReviewing(null);
    setTurns([]);
  }

  /** Append a stream's events to a turn (shifted by `offset`) and handle errors. */
  async function consume(id: number, stream: () => AsyncGenerator<AgentEvent>, controller: AbortController, offset = 0) {
    let paused = false;
    try {
      for await (const event of stream()) {
        update(id, (t) => ({ ...t, events: [...t.events, shiftSeq(event, offset)] }));
        if (event.type === "done" && event.status === "awaiting_approval") paused = true;
      }
      update(id, (t) => ({ ...t, running: false }));
      if (paused) setReviewing(id);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return signOut();
      const message = controller.signal.aborted ? "Stopped." : err instanceof Error ? err.message : String(err);
      update(id, (t) => ({ ...t, running: false, error: message }));
    }
  }

  async function runQuestion(text: string) {
    if (!text || running) return;
    const id = Date.now();
    setTurns((all) => [...all, { id, question: text, events: [], running: true }]);
    const controller = new AbortController();
    abort.current = controller;
    await consume(
      id,
      async function* () {
        conversationId.current ??= await api.createConversation();
        const body = { question: text, conversation_id: conversationId.current };
        yield* api.streamRun(body, controller.signal);
      },
      controller,
    );
  }

  async function decide(turn: Turn, decision: ApprovalDecision) {
    const request = pendingApproval(turn.events);
    if (!request || running) return;
    setReviewing(null);
    update(turn.id, (t) => ({ ...t, running: true, error: undefined }));
    const controller = new AbortController();
    abort.current = controller;
    await consume(turn.id, () => api.decide(request.run_id, decision, controller.signal), controller, maxSeq(turn.events));
  }

  function ask(e: FormEvent) {
    e.preventDefault();
    const text = question.trim();
    if (!text || running) return;
    setQuestion("");
    void runQuestion(text);
  }

  if (!authed) return null;

  return (
    <main className="chat">
      <header>
        <h1>Quarry</h1>
        <div className="actions">
          <Link className="nav-link" href="/case-study">
            Case study
          </Link>
          <button type="button" onClick={newConversation} disabled={running}>
            New conversation
          </button>
          <button type="button" onClick={signOut}>
            Sign out
          </button>
        </div>
      </header>
      <DataSourceBanner />

      <section className="turns">
        {turns.length === 0 && <p className="muted">Ask a question about the analytics database.</p>}
        {turns.map((turn) => (
          <article key={turn.id} className="turn">
            <p className="question">{turn.question}</p>
            <Timeline steps={buildTimeline(turn.events)} running={turn.running} />
            <Outcome
              turn={turn}
              busy={running}
              onReview={() => setReviewing(turn.id)}
              onRerun={(sql) => void runQuestion(rerunQuestion(sql))}
            />
          </article>
        ))}
      </section>

      {reviewTurn && approval && (
        <ApprovalModal
          key={approval.run_id + approval.seq}
          request={approval}
          busy={running}
          onDecide={(decision) => void decide(reviewTurn, decision)}
          onClose={() => setReviewing(null)}
        />
      )}

      <form className="ask" onSubmit={ask}>
        <input
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="e.g. Top 5 customers by revenue last year"
          maxLength={2000}
          aria-label="Question"
        />
        {running ? (
          <button type="button" onClick={() => abort.current?.abort()}>
            Stop
          </button>
        ) : (
          <button type="submit" disabled={!question.trim()}>
            Ask
          </button>
        )}
      </form>
    </main>
  );
}
