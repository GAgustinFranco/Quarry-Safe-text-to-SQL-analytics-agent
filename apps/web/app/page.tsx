"use client";

import { useRouter } from "next/navigation";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { ApprovalModal } from "@/app/components/ApprovalModal";
import { Composer } from "@/app/components/Composer";
import { DataSourceBanner } from "@/app/components/DataSourceBanner";
import { Results } from "@/app/components/Results";
import { SqlCode, SqlPanel } from "@/app/components/Sql";
import { Timeline } from "@/app/components/Timeline";
import { api } from "@/lib/api/browser";
import { ApiError, type ApprovalDecision, type DataSource } from "@/lib/api/client";
import type { AgentEvent } from "@/lib/api/events";
import { clearToken } from "@/lib/auth";
import { EXAMPLE_QUESTIONS } from "@/lib/examples";
import { lastDone, maxSeq, pendingApproval, rerunQuestion, rerunSql, runError, shiftSeq } from "@/lib/results";
import { buildTimeline, currentActivity, retryCount, statusLabel } from "@/lib/timeline";
import { useAuthed } from "@/lib/useAuthed";

interface Turn {
  id: number;
  question: string;
  events: AgentEvent[];
  running: boolean;
  error?: string;
}

const FAILED = new Set(["blocked", "failed", "error", "rejected"]);
const STOPPED = "Stopped.";

/** Whether a finished turn has no answer to show (a clarification or an approval request is not a failure). */
function didFail(turn: Turn): boolean {
  if (turn.running) return false;
  const done = lastDone(turn.events);
  return Boolean(turn.error) || (done ? FAILED.has(done.status) : runError(turn.events) !== undefined);
}

/** Progress of the latest turn for screen readers; failures are announced by their own alert. */
function announcement(turn: Turn | undefined): string {
  if (!turn) return "";
  if (turn.running) return currentActivity(turn.events);
  if (turn.error === STOPPED) return STOPPED;
  const done = lastDone(turn.events);
  if (didFail(turn) || !done) return "";
  return `${statusLabel(done.status)}. ${done.summary ?? done.clarification ?? ""}`;
}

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
  if (turn.running) return null;
  if (turn.error === STOPPED) return <p className="muted">{STOPPED}</p>;
  if (turn.error) return <p className="error" role="alert">{turn.error}</p>;
  const done = lastDone(turn.events);
  if (!done) {
    const failure = runError(turn.events);
    return failure ? <p className="error" role="alert">{failure.message}</p> : null;
  }
  const text = done.summary ?? done.clarification;
  const failed = FAILED.has(done.status);
  return (
    <div className={`outcome ${done.status}`}>
      {(done.status !== "answered" || !text) && <strong>{statusLabel(done.status)}</strong>}
      {text && <p className="answer">{text}</p>}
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

export default function ChatPage() {
  const router = useRouter();
  const authed = useAuthed();
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [reviewing, setReviewing] = useState<number | null>(null);
  const [source, setSource] = useState<DataSource | null>(null);
  const [latestInView, setLatestInView] = useState(true);
  const composer = useRef<HTMLTextAreaElement>(null);
  const latest = useRef<HTMLElement>(null);
  const scrollToLatest = useRef(false);
  const conversationId = useRef<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  const running = turns.some((t) => t.running);
  const latestTurn = turns.at(-1);
  const latestId = latestTurn?.id;
  const reviewTurn = turns.find((t) => t.id === reviewing);
  const approval = reviewTurn ? pendingApproval(reviewTurn.events) : undefined;

  useEffect(() => {
    if (authed === false) router.replace("/login");
  }, [authed, router]);

  useEffect(() => () => abort.current?.abort(), []);

  useEffect(() => {
    if (!authed) return;
    let active = true;
    api
      .datasource()
      .then((s) => active && setSource(s))
      .catch(() => undefined); // informational; run errors surface in the chat
    return () => {
      active = false;
    };
  }, [authed]);

  // The only automatic scroll: once per question asked, to bring it to the top. The answer appears right
  // under it, so nothing has to follow the stream and the page never moves while the user reads.
  useLayoutEffect(() => {
    if (!scrollToLatest.current) return;
    scrollToLatest.current = false;
    showLatest();
  }, [turns]);

  useEffect(() => {
    if (!latest.current) return;
    // The bottom margin leaves out the strip behind the composer.
    const observer = new IntersectionObserver(([entry]) => setLatestInView(entry.isIntersecting), {
      rootMargin: "0px 0px -160px 0px",
    });
    observer.observe(latest.current);
    return () => observer.disconnect();
  }, [latestId]);

  function showLatest() {
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    latest.current?.scrollIntoView({ block: "start", behavior: reduce ? "auto" : "smooth" });
  }

  /** Keep the keyboard in the composer, but never open the on-screen one uninvited. */
  function focusComposer() {
    if (window.matchMedia("(pointer: fine)").matches) composer.current?.focus({ preventScroll: true });
  }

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
    setLatestInView(true);
    focusComposer();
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
      const message = controller.signal.aborted ? STOPPED : err instanceof Error ? err.message : String(err);
      update(id, (t) => ({ ...t, running: false, error: message }));
    }
  }

  async function runQuestion(text: string) {
    if (!text || running) return;
    const id = Date.now();
    scrollToLatest.current = true;
    focusComposer();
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

  function ask() {
    const text = question.trim();
    if (!text || running) return;
    setQuestion("");
    void runQuestion(text);
  }

  if (!authed) return null;

  const status = latestTurn && !running ? lastDone(latestTurn.events)?.status : undefined;
  const placeholder = running
    ? "Write your next question…"
    : status === "needs_clarification"
      ? "Add the missing detail…"
      : turns.length > 0
        ? "Ask a follow-up…"
        : "Ask a question about your data…";
  const demo = !source || source.kind === "demo";

  return (
    <main className="chat">
      <DataSourceBanner source={source} />
      <p className="visually-hidden" role="status">
        {announcement(latestTurn)}
      </p>

      {turns.length === 0 ? (
        <section className="empty-chat">
          <h1>What do you want to know?</h1>
          <p className="muted">
            Quarry writes the SQL, checks that it only reads data, runs it and shows its work.
            {demo && " The demo database is an online shop, with orders from 2024 and 2025."}
          </p>
          {demo && source?.read_only !== false && (
            <ul>
              {EXAMPLE_QUESTIONS.map((q) => (
                <li key={q}>
                  <button type="button" onClick={() => void runQuestion(q)}>
                    {q}
                    <svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
                      <path d="M3 8h10M9 4l4 4-4 4" />
                    </svg>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : (
        <section className="turns">
          <h1 className="visually-hidden">Chat</h1>
          {turns.map((turn) => {
            const sql = rerunSql(turn.question);
            return (
              <article key={turn.id} ref={turn.id === latestId ? latest : undefined} className="turn">
                <h2 className="question">{sql === undefined ? turn.question : "Run my edited SQL"}</h2>
                {sql !== undefined && (
                  <pre className="sql">
                    <SqlCode sql={sql} />
                  </pre>
                )}
                <Outcome
                  turn={turn}
                  busy={running}
                  onReview={() => setReviewing(turn.id)}
                  onRerun={(edited) => void runQuestion(rerunQuestion(edited))}
                />
                <Timeline
                  steps={buildTimeline(turn.events)}
                  running={turn.running}
                  activity={currentActivity(turn.events)}
                  retries={retryCount(turn.events)}
                  failed={didFail(turn)}
                />
              </article>
            );
          })}
        </section>
      )}

      {reviewTurn && approval && (
        <ApprovalModal
          key={approval.run_id + approval.seq}
          request={approval}
          busy={running}
          onDecide={(decision) => void decide(reviewTurn, decision)}
          onClose={() => setReviewing(null)}
        />
      )}

      <div className="ask">
        {!latestInView && (
          <button type="button" className="jump" onClick={() => (showLatest(), focusComposer())}>
            Jump to latest
          </button>
        )}
        <Composer
          ref={composer}
          value={question}
          placeholder={placeholder}
          running={running}
          onChange={setQuestion}
          onAsk={ask}
          onStop={() => (abort.current?.abort(), focusComposer())}
          onNew={turns.length > 0 && !running ? newConversation : undefined}
        />
      </div>
    </main>
  );
}
