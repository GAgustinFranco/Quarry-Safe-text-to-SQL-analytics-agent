"""Conversation memory for follow-up questions ("now only for 2025").

A finished run becomes a compact `Turn`: the question, how the agent understood it, the SQL it
ran, the result's column names and row count, or the clarification it asked for. Row values and
LLM summaries are never kept: they are untrusted data (possible prompt injection) and cost tokens.

`render_history` turns the latest turns into the small text block the prompts receive. Its size is
bounded twice: at most `MAX_CONTEXT_TURNS` turns with truncated fields, then oldest turns are
dropped until it fits `MAX_CONTEXT_CHARS`, so a long conversation costs the same as a short one.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from quarry_api.agent.graph import AgentState

MAX_CONTEXT_TURNS = 3
MAX_CONTEXT_CHARS = 2_000
MAX_SQL_CHARS = 800
MAX_TEXT_CHARS = 300
MAX_COLUMNS = 12


@dataclass(frozen=True)
class Turn:
    """One past exchange: an answered query or a clarification the agent asked for."""

    question: str
    task: str | None = None  # the self-contained question `understand` produced
    sql: str | None = None  # the validated SQL that ran
    columns: tuple[str, ...] = field(default_factory=tuple)
    row_count: int | None = None
    clarification: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "columns", tuple(self.columns))


def turn_from_state(state: "AgentState") -> Turn | None:
    """Keep what a follow-up needs from a finished run; None for runs worth forgetting."""
    from quarry_api.agent.graph import AgentStatus  # local: graph imports this module

    status = state.get("status")
    if status is AgentStatus.NEEDS_CLARIFICATION:
        return Turn(question=state["question"], clarification=state.get("clarification"))
    if status is AgentStatus.ANSWERED and state["verdict"].sql:
        result = state["result"]
        return Turn(
            question=state["question"],
            task=state.get("task"),
            sql=state["verdict"].sql,
            columns=result.columns,
            row_count=result.row_count,
        )
    return None  # blocked, failed, rejected or errored runs give a follow-up nothing to build on


def render_history(
    turns: Sequence[Turn],
    *,
    max_turns: int = MAX_CONTEXT_TURNS,
    max_chars: int = MAX_CONTEXT_CHARS,
) -> str:
    """Render the latest turns, oldest first, within `max_chars` ("" when there are none)."""
    rendered = [_render_turn(turn) for turn in turns[-max_turns:]] if max_turns > 0 else []
    while rendered and len(_join(rendered)) > max_chars:
        if len(rendered) == 1:
            return _join(rendered)[:max_chars]  # the latest turn matters most: keep its start
        rendered.pop(0)
    return _join(rendered)


def _join(rendered: list[str]) -> str:
    return "\n\n".join(rendered)


def _render_turn(turn: Turn) -> str:
    lines = [f"User asked: {_clip(turn.question, MAX_TEXT_CHARS)}"]
    if turn.clarification is not None:
        lines.append(f"Assistant asked back: {_clip(turn.clarification, MAX_TEXT_CHARS)}")
    if turn.task:
        lines.append(f"Understood as: {_clip(turn.task, MAX_TEXT_CHARS)}")
    if turn.sql:
        lines.append(f"SQL: {_clip(turn.sql, MAX_SQL_CHARS)}")
    if turn.columns:
        shown = ", ".join(turn.columns[:MAX_COLUMNS])
        if len(turn.columns) > MAX_COLUMNS:
            shown += ", ..."
        lines.append(f"Result columns: {shown} ({turn.row_count} row(s))")
    return "\n".join(lines)


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())  # one line per field keeps the block compact and parseable
    return text if len(text) <= limit else text[: limit - 3] + "..."
