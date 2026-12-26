import { type AblationVariant, type FailureRow, type Outcomes, pct, rightCount } from "@/lib/caseStudy";
import { groupDigits } from "@/lib/results";

/** One block per question, right ones first. Shape carries the outcome, so it survives without colour. */
function Blocks({ outcomes, columns }: { outcomes: Outcomes; columns: number }) {
  const { right, order, missed } = outcomes;
  const text = [`${right} right`, order > 0 && `${order} right but for the order`, `${missed} missed`]
    .filter(Boolean)
    .join(", ");
  const kinds = [...Array(right).fill("right"), ...Array(order).fill("order"), ...Array(missed).fill("missed")];
  return (
    <div className="blocks" role="img" aria-label={text} title={text} style={{ gridTemplateColumns: `repeat(${columns}, 1fr)` }}>
      {kinds.map((kind: string, i) => (
        <span key={i} className={`block ${kind}`} />
      ))}
    </div>
  );
}

export function BlockLegend({ order = false }: { order?: boolean }) {
  return (
    <ul className="legend">
      <li>
        <span className="key block right" /> Right
      </li>
      {order && (
        <li>
          <span className="key block order" /> Right rows, but the gold expects an order the question never asks for
        </li>
      )}
      <li>
        <span className="key block missed" /> Missed
      </li>
    </ul>
  );
}

export type DifficultyGroup = {
  difficulty: string;
  items: number;
  runs: { model: string; accuracy: number; outcomes: Outcomes }[];
};

export function DifficultyChart({ groups }: { groups: DifficultyGroup[] }) {
  // One scale for every group, so a block has the same size everywhere.
  const columns = Math.max(...groups.map((g) => g.items));
  return groups.map((group) => (
    <div key={group.difficulty} className="block-group">
      <h3>
        <span className="capital">{group.difficulty}</span>, {group.items} questions
      </h3>
      {group.runs.map((run) => (
        <div key={run.model} className="block-row">
          <code>{run.model}</code>
          <Blocks outcomes={run.outcomes} columns={columns} />
          <strong>{pct(run.accuracy)}</strong>
        </div>
      ))}
    </div>
  ));
}

/** Bars for one category, one per model in a fixed order. */
export function FailureBars({ row, models, max }: { row: FailureRow; models: string[]; max: number }) {
  return (
    <ul className="hbars">
      {row.counts.map((count, i) => (
        <li key={models[i]}>
          <span className="visually-hidden">{models[i]}: </span>
          <span className="hbar" style={{ flexGrow: count / max, background: `var(--series-${i + 1})` }} />
          <span className="count">{count}</span>
          <span style={{ flexGrow: 1 - count / max }} />
        </li>
      ))}
    </ul>
  );
}

export function AblationChart({ variants, items }: { variants: AblationVariant[]; items: number }) {
  const maxTokens = Math.max(...variants.map((v) => v.input_tokens_per_item));
  return (
    <ul className="variants">
      {variants.map((v) => {
        const right = rightCount(v.execution_accuracy, items);
        const share = v.input_tokens_per_item / maxTokens;
        return (
          <li key={v.variant}>
            <h3>
              <code>{v.variant}</code>
            </h3>
            <p className="muted small">{v.description}</p>
            <div className="variant-row">
              <Blocks outcomes={{ right, order: 0, missed: items - right }} columns={items} />
              <span>
                <strong>{right}</strong> of {items} right
              </span>
            </div>
            <div className="variant-row">
              <span className="hbar neutral" style={{ width: `${share * 100}%` }} />
              <span>
                <strong>{groupDigits(Math.round(v.input_tokens_per_item))}</strong> input tokens
              </span>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
