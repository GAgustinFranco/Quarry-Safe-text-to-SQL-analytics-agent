"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { Timeline } from "@/app/components/Timeline";
import { api } from "@/lib/api/browser";
import { ApiError } from "@/lib/api/client";
import type { AgentEvent } from "@/lib/api/events";
import { clearToken, loadToken } from "@/lib/auth";
import { buildTimeline, retryCount, statusLabel } from "@/lib/timeline";

interface Turn {
  id: number;
  question: string;
  events: AgentEvent[];
  running: boolean;
  error?: string;
}

function Outcome({ turn }: { turn: Turn }) {
  const done = turn.events.find((e) => e.type === "done");
  if (turn.error) return <p className="error" role="alert">{turn.error}</p>;
  if (!done) return null;
  const text = done.summary ?? done.clarification ?? done.error;
  const retries = retryCount(turn.events);
  return (
    <div className={`outcome ${done.status}`}>
      <strong>{statusLabel(done.status)}</strong>
      {done.row_count != null && <span className="muted"> · {done.row_count} rows</span>}
      {retries > 0 && <span className="muted"> · {retries} {retries === 1 ? "retry" : "retries"}</span>}
      {text && <p>{text}</p>}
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
  const conversationId = useRef<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  const running = turns.some((t) => t.running);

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
    setTurns([]);
  }

  async function ask(e: FormEvent) {
    e.preventDefault();
    const text = question.trim();
    if (!text || running) return;
    const id = Date.now();
    setTurns((all) => [...all, { id, question: text, events: [], running: true }]);
    setQuestion("");
    const controller = new AbortController();
    abort.current = controller;
    try {
      conversationId.current ??= await api.createConversation();
      const body = { question: text, conversation_id: conversationId.current };
      for await (const event of api.streamRun(body, controller.signal)) {
        update(id, (t) => ({ ...t, events: [...t.events, event] }));
      }
      update(id, (t) => ({ ...t, running: false }));
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return signOut();
      const message = controller.signal.aborted ? "Stopped." : err instanceof Error ? err.message : String(err);
      update(id, (t) => ({ ...t, running: false, error: message }));
    }
  }

  if (!authed) return null;

  return (
    <main className="chat">
      <header>
        <h1>Quarry</h1>
        <div className="actions">
          <button type="button" onClick={newConversation} disabled={running}>
            New conversation
          </button>
          <button type="button" onClick={signOut}>
            Sign out
          </button>
        </div>
      </header>

      <section className="turns">
        {turns.length === 0 && <p className="muted">Ask a question about the analytics database.</p>}
        {turns.map((turn) => (
          <article key={turn.id} className="turn">
            <p className="question">{turn.question}</p>
            <Timeline steps={buildTimeline(turn.events)} running={turn.running} />
            <Outcome turn={turn} />
          </article>
        ))}
      </section>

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
