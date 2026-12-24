"use client";
// Reliability diagram: for each 10-point band of forecasts, the mean forecast (x) against the
// share of those bills that became law (y), with the 95% Wilson interval of that share as a
// vertical bar. A well-calibrated model sits on the diagonal. Dot area shows how many bills a
// band holds, so a stray dot resting on six bills does not look like one resting on thousands.
// One series in one ink; the table beside it holds the same numbers.
import { useCallback } from "react";
import { PlotFigure } from "../PlotFigure";
import { pct1 } from "./format";

const INK = "#1e293b";
const MUTED = "#64748b";
const SURFACE = "#ffffff";

export type Bin = { lo: number; hi: number; n: number; mean_p: number; observed: number; wilson_lo: number; wilson_hi: number };

export function ReliabilityChart({ bins, label }: { bins: Bin[]; label: string }) {
  const build = useCallback(
    (Plot: typeof import("@observablehq/plot"), width: number) => {
      const size = Math.min(width, 440);
      const pct = (v: number) => `${Math.round(v * 100)}%`;
      return {
        width: size,
        height: size,
        marginLeft: 48,
        marginBottom: 40,
        marginRight: 16,
        marginTop: 28, // room for the y-axis label above the 100% tick
        style: { fontFamily: "var(--font-inter), system-ui, sans-serif", fontSize: "12px", color: MUTED },
        x: { domain: [0, 1], label: "Forecast \u2192", tickFormat: pct, ticks: 5, grid: true },
        y: { domain: [0, 1], label: "\u2191 Became law", tickFormat: pct, ticks: 5, grid: true },
        r: { range: [3, 10] },
        marks: [
          Plot.frame({ stroke: "#e2e8f0" }),
          Plot.line(
            [
              [0, 0],
              [1, 1],
            ],
            { stroke: "#94a3b8", strokeDasharray: "4,4" },
          ),
          Plot.ruleX(bins, { x: "mean_p", y1: "wilson_lo", y2: "wilson_hi", stroke: INK, strokeWidth: 2, strokeOpacity: 0.45 }),
          Plot.dot(bins, { x: "mean_p", y: "observed", r: "n", fill: INK, stroke: SURFACE, strokeWidth: 2 }),
          Plot.tip(
            bins,
            Plot.pointer({
              x: "mean_p",
              y: "observed",
              title: (b: Bin) =>
                `Forecasts ${Math.round(b.lo * 100)}-${Math.round(b.hi * 100)}%: ${b.n.toLocaleString("en-US")} bills\nMean forecast ${pct1(b.mean_p)}\nBecame law ${pct1(b.observed)} (95% interval ${pct1(b.wilson_lo)}-${pct1(b.wilson_hi)})`,
              maxRadius: 24,
            }),
          ),
        ],
      };
    },
    [bins],
  );
  return <PlotFigure build={build} label={label} height={440} />;
}
