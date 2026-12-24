"use client";
// The odds-over-time line: one series, so no legend. A 2px line, event markers on it (8px, with
// a 2px ring in the surface color so they stand off the line), a recessive grid and a fixed
// 0-100% axis so a small move never looks like a large one. Hover shows the day's forecast, or
// the event's LIS text.
import { useCallback } from "react";
import type { BillDetail } from "@/lib/contract";
import { formatDate, formatPercent } from "@/lib/format";
import { dayTicks, markersOnLine } from "@/lib/trajectory";
import { PlotFigure } from "../PlotFigure";

const INK = "#1e293b"; // slate-800: the series
const MUTED = "#64748b"; // slate-500: axes and grid text
const SURFACE = "#ffffff";

const parse = (d: string) => new Date(`${d}T12:00:00Z`); // noon UTC: no day shift in any zone

export function OddsChart({ trajectory, events, label }: Pick<BillDetail, "trajectory" | "events"> & { label: string }) {
  const build = useCallback(
    (Plot: typeof import("@observablehq/plot"), width: number) => {
      const points = trajectory.map((t) => ({ date: parse(t.date), p: t.p_law, day: t.date }));
      const markers = markersOnLine(trajectory, events).map((m) => ({ ...m, at: parse(m.date) }));
      const axis = dayTicks(trajectory[0].date, trajectory[trajectory.length - 1].date, width < 500 ? 4 : 7);
      return {
        width,
        height: 240,
        marginLeft: 44,
        marginRight: 32, // room for half of the last date label
        marginBottom: 32,
        style: { fontFamily: "var(--font-inter), system-ui, sans-serif", fontSize: "12px", color: MUTED },
        x: {
          type: "utc" as const,
          label: null,
          ticks: axis.ticks.map(parse),
          tickFormat: axis.unit === "month" ? "%b" : "%b %-d",
        },
        y: { domain: [0, 1], label: null, tickFormat: (v: number) => `${Math.round(v * 100)}%`, ticks: 5, grid: true },
        marks: [
          Plot.ruleY([0], { stroke: "#cbd5e1" }),
          Plot.lineY(points, { x: "date", y: "p", stroke: INK, strokeWidth: 2, curve: "step-after" }),
          Plot.dot(markers, { x: "at", y: "p_law", r: 4, fill: INK, stroke: SURFACE, strokeWidth: 2 }),
          Plot.ruleX(points, Plot.pointerX({ x: "date", stroke: "#94a3b8", strokeDasharray: "2,3" })),
          Plot.tip(
            points,
            Plot.pointerX({
              x: "date",
              y: "p",
              title: (d: (typeof points)[number]) => `${formatDate(d.day)}\n${formatPercent(d.p)} chance`,
            }),
          ),
          Plot.tip(
            markers,
            Plot.pointer({
              x: "at",
              y: "p_law",
              title: (m: (typeof markers)[number]) => `${formatDate(m.date)}\n${m.text}`,
              maxRadius: 12,
            }),
          ),
        ],
      };
    },
    [trajectory, events],
  );
  return <PlotFigure build={build} label={label} height={240} />;
}
