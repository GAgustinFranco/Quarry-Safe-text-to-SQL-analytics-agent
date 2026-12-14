# ADR 0001: LangGraph for the agent loop, with our own provider layer

- Status: accepted (T08)
- Date: 2026

## Context

The agent is a fixed pipeline with loops and a pause: understand → retrieve schema → generate SQL
→ validate → estimate cost → (human approval) → execute → repair on failure (max 3) → chart →
summarize. It must stream progress events, pause for approval and resume later (possibly in
another process), and be testable offline with a fake LLM.

Options considered: a hand-written `while` loop, LangChain agents (tool-calling, the model picks
the next step), LangGraph `StateGraph`.

## Decision

Use LangGraph `StateGraph` with explicit nodes and conditional edges; nodes call **Quarry's own
provider layer** (`providers/`), not LangChain model wrappers. State is checkpointed in Postgres
(`langgraph-checkpoint-postgres`) and the approval step uses `interrupt()`.

## Consequences

- The control flow is deterministic and visible in code: the model fills in SQL, it never decides
  whether validation or the read-only executor runs. That is the property the security model needs.
- Durable pause/resume for human approval comes for free from the checkpointer; approval works
  across requests and restarts.
- One node per step maps directly to SSE events and the UI timeline.
- Our provider layer keeps token/cost/latency accounting, retries and pacing uniform across
  fake/Ollama/Gemini/Groq, without LangChain's abstraction or version churn.
- Cost: a dependency and its checkpoint schema in the app DB; a plain loop would be ~100 lines less
  but would need its own persistence for approvals.
