"use client";

import { useRouter } from "next/navigation";
import { type Ref, useEffect, useLayoutEffect, useRef, useState } from "react";

import { ApprovalModal } from "@/app/components/ApprovalModal";
import { Composer } from "@/app/components/Composer";
import { DataSourceBanner } from "@/app/components/DataSourceBanner";
import { Notice } from "@/app/components/Notice";
import { Results } from "@/app/components/Results";
import { SqlCode, SqlPanel } from "@/app/components/Sql";
import { Timeline } from "@/app/components/Timeline";
import { api } from "@/lib/api/browser";
import { ApiError, type ApprovalDecision, type DataSource } from "@/lib/api/client";
import type { AgentEvent } from "@/lib/api/events";
import { clearToken } from "@/lib/auth";
import { EXAMPLE_QUESTIONS } from "@/lib/examples";
import { canReview, type RequestFailure, turnNotice } from "@/lib/notices";
import { approvalRequest, lastDone, maxSeq, pendingApproval, rerunQuestion, rerunSql, shiftSeq } from "@/lib/results";
import { buildTimeline, currentActivity, retryCount, readableSpaces, statusLabel } from "@/lib/timeline";
import { useAuthed } from "@/lib/useAuthed";

interface Turn {
  id: number;
  question: string;
  events: AgentEvent[];
  running: boolean;
  failure?: RequestFailure;
}

const STOPPED = "Stopped.";
/** Characters; about four lines on a phone at heading size. */
const LONG_QUESTION = 160;

/** Whether a finished turn went wrong (a clarification, an approval request or a rejection did not). */
function didFail(turn: Turn): boolean {
  return !turn.running && (turn.failure !== undefined || turnNotice(turn.events)?.tone === "error");
}

/** What to tell the user about an exception while reading a stream. */
function toFailure(err: unknown): RequestFailure {
  if (err instanceof ApiError) return { message: err.message, status: err.status };
  // `fetch` reports every network problem as a TypeError, with a text that differs per browser.
  if (err instanceof TypeError) return { message: "The connection to the server was lost." };
  return { message: err instanceof Error ? err.message : String(err) };
}

/** Progress of the latest turn for screen readers; failures are announced by their own alert. */
function announcement(turn: Turn | undefined): string {
  if (!turn) return "";
  if (turn.running) return currentActivity(turn.events);
  if (turn.failure?.message === STOPPED) return STOPPED;
  const done = lastDone(turn.events);
  if (didFail(turn) || !done) return "";
  return `${statusLabel(done.status)}. ${done.summary ?? done.clarification ?? ""}`;
}

function Question({ text }: { text: string }) {
  if (text.length <= LONG_QUESTION && text.split("\n").length <= 4) return <h2 className="question">{text}</h2>;
  return (
    <details className="cell question-fold">
      <summary>
        <h2 className="question long clamp">{text}</h2>
        <span className="more">Show more</span>
        <span className="less">Show less</span>
      </summary>
    </details>
  );
}

function Outcome({
  turn,
  busy,
  reviewButton,
  onReview,
  onRerun,
}: {
  turn: Turn;
  busy: boolean;
  /** Set for the turn under review: the focus comes back to its button. */
  reviewButton?: Ref<HTMLButtonElement>;
  onReview: () => void;
  onRerun: (sql: string) => void;
}) {
  if (turn.running) return null;
  const review = canReview(turn.events, turn.failure) && (
    <div className="row">
      <button ref={reviewButton} type="submit" onClick={onReview} disabled={busy}>
        Review query
      </button>
    </div>
  );
  if (turn.failure?.message === STOPPED) {
    return (
      <>
        <p className="muted">{STOPPED}</p>
        {review}
      </>
    );
  }

  const done = turn.failure ? undefined : lastDone(turn.events);
  const notice = turnNotice(turn.events, turn.failure);
  const sql = done?.sql && done.status !== "awaiting_approval" && (
    <details className="sql-details" open={didFail(turn)}>
      <summary>SQL</summary>
      <SqlPanel key={done.run_id} sql={done.sql} disabled={busy} onRerun={onRerun} rerunQuestion={rerunQuestion} />
    </details>
  );
  if (notice) {
    return (
      <>
        <Notice tone={notice.tone} title={notice.title}>
          {notice.reason && <p className="notice-reason">{notice.reason}</p>}
          {notice.next && <p className="muted">{notice.next}</p>}
          {review}
        </Notice>
        {sql}
      </>
    );
  }
  return (
    done && (
      <div className="outcome">
        {done.summary ? <p className="answer">{readableSpaces(done.summary)}</p> : <strong>{statusLabel(done.status)}</strong>}
        <Results done={done} />
        {sql}
      </div>
    )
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
  const reviewButton = useRef<HTMLButtonElement>(null);
  const abort = useRef<AbortController | null>(null);
  const running = turns.some((t) => t.running);
  const latestTurn = turns.at(-1);
  const latestId = latestTurn?.id;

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
      const failure = controller.signal.aborted ? { message: STOPPED } : toFailure(err);
      update(id, (t) => ({ ...t, running: false, failure }));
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
    // "Review query" goes away with this update, so the focus needs a new place first.
    reviewButton.current?.closest("article")?.focus({ preventScroll: true });
    focusComposer();
    setReviewing(null);
    update(turn.id, (t) => ({ ...t, running: true, failure: undefined }));
    const controller = new AbortController();
    abort.current = controller;
    await consume(turn.id, () => api.decide(request.run_id, decision, controller.signal), controller, maxSeq(turn.events));
  }

  function decideLater() {
    reviewButton.current?.focus({ preventScroll: true });
    setReviewing(null);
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
    ? "Your next question…"
    : status === "needs_clarification"
      ? "Add the missing detail…"
      : turns.length > 0
        ? "Ask a follow-up…"
        : "Ask about your data…";
  const demo = !source || source.kind === "demo";

  return (
    <main id="main" tabIndex={-1} className="chat">
      {turns.length > 0 && <DataSourceBanner source={source} />}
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
          {/* Last, because it arrives late: here it pushes nothing. */}
          <DataSourceBanner source={source} />
        </section>
      ) : (
        <section className="turns">
          <h1 className="visually-hidden">Chat</h1>
          {turns.map((turn) => {
            const sql = rerunSql(turn.question);
            const approval = approvalRequest(turn.events);
            return (
              <article key={turn.id} ref={turn.id === latestId ? latest : undefined} tabIndex={-1} className="turn">
                <Question text={sql === undefined ? turn.question : "Run my edited SQL"} />
                {sql !== undefined && (
                  <pre className="sql">
                    <SqlCode sql={sql} />
                  </pre>
                )}
                <Outcome
                  turn={turn}
                  busy={running}
                  reviewButton={turn.id === reviewing ? reviewButton : undefined}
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
                {approval && (
                  <ApprovalModal
                    key={approval.run_id + approval.seq}
                    request={approval}
                    open={turn.id === reviewing}
                    onDecide={(decision) => void decide(turn, decision)}
                    onClose={decideLater}
                  />
                )}
              </article>
            );
          })}
        </section>
      )}

      <div className="ask">
        {/* Always mounted, so it can fade both ways. While hidden it takes no focus and no clicks. */}
        <button type="button" className={latestInView ? "jump" : "jump shown"} onClick={() => (showLatest(), focusComposer())}>
          Jump to latest
        </button>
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
