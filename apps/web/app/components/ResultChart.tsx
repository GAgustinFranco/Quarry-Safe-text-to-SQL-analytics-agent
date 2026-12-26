"use client";

import { useId } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  LabelList,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { type ChartModel, type Datum, groupDigits, shortNumber } from "@/lib/results";

type SeriesModel = Extract<ChartModel, { kind: "line" | "bar" }>;

// Colours come from the tokens in globals.css, so they follow the theme. Series keep a fixed order, never cycled.
const SERIES = [1, 2, 3, 4, 5, 6, 7, 8].map((n) => `var(--series-${n})`);
const AXIS = "var(--control)";
const LABEL_CHARS = 18;

const tick = { fill: "var(--muted)", fontSize: 12 };
const axisProps = { stroke: AXIS, tick, tickLine: false } as const;
const margin = { top: 8, right: 16, bottom: 0, left: 0 };
const grid = { stroke: "var(--border)" };

function shorten(text: string): string {
  const chars = Array.from(text.replace(/\s+/g, " "));
  return chars.length > LABEL_CHARS ? `${chars.slice(0, LABEL_CHARS - 1).join("")}…` : chars.join("");
}

function isLarge(values: readonly (number | null)[]): boolean {
  return values.some((v) => Math.abs(v ?? 0) >= 10_000);
}

/** Value first, then its name: the reader already knows the series and wants the number. */
function Tip({ title, rows }: { title?: string; rows: { name: string; value: number | null; color?: string }[] }) {
  return (
    <div className="chart-tip">
      {title && <div className="muted">{title}</div>}
      {rows.map((row, i) => (
        <div key={i} className="tip-row">
          {row.color && <span className="key" style={{ background: row.color }} />}
          <strong>{row.value === null ? "No value" : groupDigits(row.value)}</strong>
          <span className="muted">{row.name}</span>
        </div>
      ))}
    </div>
  );
}

/** One plot with some of the series, on one axis. */
function Panel({ model, series, sync }: { model: SeriesModel; series: number[]; sync: string }) {
  const { data, names, horizontal } = model;
  const values = data.flatMap((d) => series.map((i) => d.v[i]));
  const compact = isLarge(values);
  const format = (n: number) => shortNumber(n, compact);
  const negative = values.some((v) => (v ?? 0) < 0);
  // A lone series writes its values next to the bars, so it needs neither axis nor grid.
  const labelled = horizontal && series.length === 1;
  // Panels share one width, so their dates line up.
  const axisWidth = model.panels.length > 1 ? 52 : "auto";
  const tooltip = (
    <Tooltip
      isAnimationActive={false}
      cursor={model.kind === "line" ? { stroke: AXIS } : { fill: "var(--sunken)", stroke: "none" }}
      content={({ active, payload }) => {
        const d = payload?.[0]?.payload as Datum | undefined;
        if (!active || !d) return null;
        const color = (i: number) => (series.length > 1 ? SERIES[i] : undefined);
        return <Tip title={d.x} rows={series.map((i) => ({ name: names[i], value: d.v[i], color: color(i) }))} />;
      }}
    />
  );

  if (model.kind === "line") {
    return (
      <ResponsiveContainer width="100%" height={model.panels.length > 1 ? 180 : 280}>
        <LineChart data={data} margin={margin} syncId={sync}>
          <CartesianGrid {...grid} vertical={false} />
          {/* The padding leaves room for the first and last date. */}
          <XAxis dataKey="x" {...axisProps} padding={{ left: 24, right: 24 }} interval="equidistantPreserveStart" minTickGap={16} />
          <YAxis {...axisProps} axisLine={false} width={axisWidth} tickFormatter={format} />
          {tooltip}
          {series.map((i) => (
            <Line
              key={i}
              name={names[i]}
              dataKey={(d: Datum) => d.v[i]}
              stroke={SERIES[i]}
              strokeWidth={2}
              strokeLinejoin="round"
              strokeLinecap="round"
              isAnimationActive={false}
              // Nulls stay as gaps. A value with a gap on both sides has no line, so it gets a dot.
              dot={({ cx, cy, index, key }) => {
                const alone = (data[index - 1]?.v[i] ?? null) === null && (data[index + 1]?.v[i] ?? null) === null;
                return alone && (data[index]?.v[i] ?? null) !== null ? (
                  <circle key={key} cx={cx} cy={cy} r={4} fill={SERIES[i]} />
                ) : (
                  <g key={key} />
                );
              }}
              activeDot={{ r: 4, stroke: "var(--surface)", strokeWidth: 2 }}
            />
          ))}
        </LineChart>
      </ResponsiveContainer>
    );
  }

  const bars = series.map((i) => (
    <Bar
      key={i}
      name={names[i]}
      dataKey={(d: Datum) => d.v[i]}
      fill={SERIES[i]}
      maxBarSize={24}
      // Recharts drops zero-width bars with their label; 0 must not look like a missing value.
      minPointSize={labelled ? 1 : 0}
      radius={horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]}
      isAnimationActive={false}
    >
      {labelled && (
        <LabelList
          position="right"
          fill="var(--fg)"
          fontSize={12}
          formatter={(v) => (typeof v === "number" ? format(v) : "")}
        />
      )}
    </Bar>
  ));

  if (horizontal) {
    const longest = Math.max(...data.map((d) => Array.from(shorten(d.x)).length));
    const height = data.length * (series.length === 1 ? 32 : series.length * 14 + 12) + (labelled ? 16 : 40);
    return (
      <ResponsiveContainer width="100%" height={height}>
        <BarChart data={data} layout="vertical" margin={margin} barGap={2} barCategoryGap={labelled ? 6 : 5}>
          {!labelled && <CartesianGrid {...grid} horizontal={false} />}
          {/* The padding is the room for the value labels. */}
          <XAxis
            type="number"
            {...axisProps}
            axisLine={false}
            hide={labelled}
            domain={labelled ? [(min: number) => Math.min(0, min), (max: number) => Math.max(0, max)] : undefined}
            tickFormatter={format}
            padding={labelled ? { left: negative ? 56 : 0, right: 56 } : undefined}
          />
          <YAxis
            type="category"
            dataKey="x"
            {...axisProps}
            axisLine={!negative}
            width={Math.min(140, longest * 7 + 24)}
            interval={0}
            tickFormatter={shorten}
          />
          {tooltip}
          {negative && <ReferenceLine x={0} stroke={AXIS} />}
          {bars}
        </BarChart>
      </ResponsiveContainer>
    );
  }

  return (
    <ResponsiveContainer width="100%" height={model.panels.length > 1 ? 180 : 280}>
      <BarChart data={data} margin={margin} syncId={sync} barGap={2} barCategoryGap="20%">
        <CartesianGrid {...grid} vertical={false} />
        <XAxis dataKey="x" {...axisProps} axisLine={!negative} minTickGap={8} tickFormatter={shorten} />
        <YAxis {...axisProps} axisLine={false} width={axisWidth} tickFormatter={format} />
        {tooltip}
        {negative && <ReferenceLine y={0} stroke={AXIS} />}
        {bars}
      </BarChart>
    </ResponsiveContainer>
  );
}

function SeriesChart({ model }: { model: SeriesModel }) {
  const sync = useId();
  const split = model.panels.length > 1;
  return (
    <>
      {model.title && <p className="chart-title">{model.title}</p>}
      {!split && model.names.length > 1 && (
        <ul className="legend">
          {model.names.map((name, i) => (
            <li key={i}>
              <span className="key" style={{ background: SERIES[i] }} />
              {name}
            </li>
          ))}
        </ul>
      )}
      {model.panels.map((series) => (
        <div key={series[0]}>
          {split && <p className="chart-title">{model.names[series[0]]}</p>}
          <Panel model={model} series={series} sync={sync} />
        </div>
      ))}
    </>
  );
}

function Histogram({ model }: { model: Extract<ChartModel, { kind: "histogram" }> }) {
  return (
    <>
      <p className="chart-title">Number of rows by {model.x}</p>
      <ResponsiveContainer width="100%" height={280}>
        <BarChart data={model.data} margin={margin} barCategoryGap={1}>
          <CartesianGrid {...grid} vertical={false} />
          <XAxis dataKey="x" {...axisProps} minTickGap={16} />
          <YAxis {...axisProps} axisLine={false} width="auto" allowDecimals={false} tickFormatter={(n: number) => shortNumber(n)} />
          <Tooltip
            isAnimationActive={false}
            cursor={{ fill: "var(--sunken)", stroke: "none" }}
            content={({ active, payload }) => {
              const d = payload?.[0]?.payload as Datum | undefined;
              return active && d ? <Tip title={d.x} rows={[{ name: d.v[0] === 1 ? "row" : "rows", value: d.v[0] }]} /> : null;
            }}
          />
          {/* Bins touch, so they fill their slot: the 24 px cap is for separate bars. */}
          <Bar dataKey={(d: Datum) => d.v[0]} fill={SERIES[0]} radius={[4, 4, 0, 0]} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
    </>
  );
}

function ScatterPlot({ model }: { model: Extract<ChartModel, { kind: "scatter" }> }) {
  const compactX = isLarge(model.data.map((d) => d.x));
  const compactY = isLarge(model.data.map((d) => d.y));
  return (
    <>
      <p className="chart-title">{model.y}</p>
      <ResponsiveContainer width="100%" height={280}>
        <ScatterChart margin={margin}>
          <CartesianGrid {...grid} />
          <XAxis type="number" dataKey="x" {...axisProps} minTickGap={16} tickFormatter={(n: number) => shortNumber(n, compactX)} />
          <YAxis type="number" dataKey="y" {...axisProps} axisLine={false} width="auto" tickFormatter={(n: number) => shortNumber(n, compactY)} />
          <Tooltip
            isAnimationActive={false}
            cursor={{ stroke: AXIS }}
            content={({ active, payload }) => {
              const d = payload?.[0]?.payload as { x: number; y: number } | undefined;
              return active && d ? <Tip rows={[{ name: model.y, value: d.y }, { name: model.x, value: d.x }]} /> : null;
            }}
          />
          <Scatter
            data={model.data}
            isAnimationActive={false}
            // The clear circle makes a small point easy to hit; the ring keeps overlapping points apart.
            shape={({ cx, cy }: { cx?: number; cy?: number }) => (
              <g>
                <circle cx={cx} cy={cy} r={12} fill="transparent" />
                <circle cx={cx} cy={cy} r={5} fill={SERIES[0]} stroke="var(--surface)" strokeWidth={1.5} />
              </g>
            )}
          />
        </ScatterChart>
      </ResponsiveContainer>
      <p className="chart-title axis-title">{model.x}</p>
    </>
  );
}

function describe(model: Exclude<ChartModel, { kind: "single_value" }>): string {
  if (model.kind === "histogram") return `Histogram of ${model.x}`;
  if (model.kind === "scatter") return `Scatter chart of ${model.y} against ${model.x}`;
  return `${model.kind === "line" ? "Line" : "Bar"} chart of ${model.title ?? model.names.join(", ")}, per ${model.x}`;
}

/** Draws the chart spec the agent recommended; the table view always holds the full data. */
export function ResultChart({ model }: { model: ChartModel }) {
  if (model.kind === "single_value") {
    return (
      <div className="hero">
        <div className={model.value.length > 14 ? "hero-value long" : "hero-value"}>{model.value}</div>
        <div className="muted">{model.label}</div>
        {model.context.length > 0 && (
          <dl>
            {model.context.map((c, i) => (
              <div key={i}>
                <dt>{c.label}</dt>
                <dd>{c.value}</dd>
              </div>
            ))}
          </dl>
        )}
      </div>
    );
  }
  return (
    // A group, not an image: the plot inside takes the focus and the arrow keys move its tooltip.
    <div className="chart" role="group" aria-label={`${describe(model)}. The table view has every value.`}>
      {model.kind === "scatter" ? (
        <ScatterPlot model={model} />
      ) : model.kind === "histogram" ? (
        <Histogram model={model} />
      ) : (
        <SeriesChart model={model} />
      )}
    </div>
  );
}
