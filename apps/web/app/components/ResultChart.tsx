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

// Validated categorical palette (light surface), assigned in fixed order, never cycled.
const SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
const INK = "#666666";
const GRID = "#e7e7e7";
const AXIS = "#c2c2c2";

const axisProps = { stroke: AXIS, tick: { fill: INK, fontSize: 12 }, tickLine: false } as const;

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
            <Tooltip cursor={{ strokeDasharray: "3 3" }} itemStyle={{ color: "#191919" }} />
            <Scatter data={model.data} fill={SERIES[0]} />
          </ScatterChart>
        ) : model.kind === "line" ? (
          <LineChart data={model.data} margin={{ top: 8, right: 16, bottom: 8, left: 0 }}>
            <CartesianGrid stroke={GRID} vertical={false} />
            <XAxis dataKey={model.x} {...axisProps} />
            <YAxis {...axisProps} axisLine={false} />
            <Tooltip itemStyle={{ color: "#191919" }} />
            {model.keys.length > 1 && <Legend wrapperStyle={{ color: INK, fontSize: 12 }} />}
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
            <Tooltip cursor={{ fill: "rgba(11,11,11,0.05)" }} itemStyle={{ color: "#191919" }} />
            {model.keys.length > 1 && <Legend wrapperStyle={{ color: INK, fontSize: 12 }} />}
            {model.keys.map((key, i) => (
              <Bar key={key} dataKey={key} fill={SERIES[i]} radius={[4, 4, 0, 0]} />
            ))}
          </BarChart>
        )}
      </ResponsiveContainer>
    </div>
  );
}
