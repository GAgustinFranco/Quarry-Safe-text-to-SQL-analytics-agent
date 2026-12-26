import type { FormEvent, KeyboardEvent, RefObject } from "react";

const MAX_QUESTION = 2000;
const SHOW_COUNT_FROM = 1800;

/** Question box: grows with the text, Enter asks, and the draft stays editable while a run is live. */
export function Composer({
  ref,
  value,
  placeholder,
  running,
  onChange,
  onAsk,
  onStop,
  onNew,
}: {
  ref: RefObject<HTMLTextAreaElement | null>;
  value: string;
  placeholder: string;
  running: boolean;
  onChange: (value: string) => void;
  onAsk: () => void;
  onStop: () => void;
  /** Absent while there is no conversation to leave, or a run is live. */
  onNew?: () => void;
}) {
  function submit(e: FormEvent) {
    e.preventDefault();
    onAsk();
  }

  function onKeyDown(e: KeyboardEvent) {
    // While an input method is composing, Enter picks a candidate.
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
    e.preventDefault();
    onAsk();
  }

  return (
    <form onSubmit={submit}>
      <div className="composer">
        <textarea
          ref={ref}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder={placeholder}
          rows={1}
          maxLength={MAX_QUESTION}
          enterKeyHint="send"
          aria-label="Question"
        />
        {running ? (
          <button key="stop" type="button" onClick={onStop}>
            Stop
          </button>
        ) : (
          <button key="ask" type="submit" disabled={!value.trim()}>
            Ask
          </button>
        )}
      </div>
      <div className="composer-foot">
        {value.length >= SHOW_COUNT_FROM ? (
          <span>
            {value.length} of {MAX_QUESTION} characters
          </span>
        ) : (
          <span className="keys">Enter to ask, Shift + Enter for a new line</span>
        )}
        {onNew && (
          <button type="button" onClick={onNew}>
            New conversation
          </button>
        )}
      </div>
    </form>
  );
}
