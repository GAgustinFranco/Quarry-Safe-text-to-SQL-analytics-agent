"use client";

import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import type { ChartModel } from "@/lib/results";

// Colours come from the tokens in globals.css, so they follow the theme. Series keep a fixed order, never cycled.
const SERIES = [1, 2, 3, 4, 5, 6, 7, 8].map((n) => `var(--series-${n})`);
const INK = "var(--muted)";
const GRID = "var(--border)";
const AXIS = "var(--control)";

const axisProps = { stroke: AXIS, tick: { fill: INK, fontSize: 12 }, tickLine: false } as const;
const tooltipProps = {
  contentStyle: { background: "var(--surface)", borderColor: "var(--control)", borderRadius: "var(--radius-md)" },
  itemStyle: { color: "var(--fg)" },
} as const;

// Recharts colours legend text like its series, which is not readable enough; the swatch carries the colour.
const legendProps = {
  wrapperStyle: { fontSize: 12 },
  formatter: (name: string) => <span style={{ color: INK }}>{name}</span>,
};

/** Draws the chart spec the agent recommended; the table below always holds the full data. */
export function ResultChart({ model }: { model: ChartModel }) {
  if (model.kind === "single_value") {
    return (
      <div className="hero" aria-label={`${model.label}: ${model.value}`}>
        <div className="hero-value">{model.value}</div>
        <div className="muted">{model.label}</div>
      </div>
    );
  }

  return (
    <div className="chart" role="img" aria-label={`${model.kind} chart of the result`}>
      <ResponsiveContainer width="100%" height={280}>
        {model.kind === "scatter" ? (
          <ScatterChart margin={{ top: 8, right: 16, bottom: 8, left: 0 }}>
            <CartesianGrid stroke={GRID} vertical={false} />
            <XAxis type="number" dataKey={model.x} name={model.x} {...axisProps} />
            <YAxis type="number" dataKey={model.y} name={model.y} {...axisProps} axisLine={false} />
            <Tooltip cursor={{ stroke: AXIS, strokeDasharray: "3 3" }} {...tooltipProps} />
            <Scatter data={model.data} fill={SERIES[0]} />
          </ScatterChart>
        ) : model.kind === "line" ? (
          <LineChart data={model.data} margin={{ top: 8, right: 16, bottom: 8, left: 0 }}>
            <CartesianGrid stroke={GRID} vertical={false} />
            <XAxis dataKey={model.x} {...axisProps} />
            <YAxis {...axisProps} axisLine={false} />
            <Tooltip cursor={{ stroke: AXIS }} {...tooltipProps} />
            {model.keys.length > 1 && <Legend {...legendProps} />}
            {model.keys.map((key, i) => (
              <Line key={key} dataKey={key} stroke={SERIES[i]} strokeWidth={2} dot={false} connectNulls />
            ))}
          </LineChart>
        ) : (
          <BarChart
            data={model.data}
            margin={{ top: 8, right: 16, bottom: 8, left: 0 }}
            barCategoryGap={model.kind === "histogram" ? 2 : "20%"}
            barGap={2}
          >
            <CartesianGrid stroke={GRID} vertical={false} />
            <XAxis dataKey={model.kind === "histogram" ? "bin" : model.x} {...axisProps} />
            <YAxis {...axisProps} axisLine={false} allowDecimals={model.kind !== "histogram"} />
            <Tooltip cursor={{ fill: "var(--sunken)" }} {...tooltipProps} />
            {model.keys.length > 1 && <Legend {...legendProps} />}
            {model.keys.map((key, i) => (
              <Bar key={key} dataKey={key} fill={SERIES[i]} radius={[4, 4, 0, 0]} />
            ))}
          </BarChart>
        )}
      </ResponsiveContainer>
    </div>
  );
}
