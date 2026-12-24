"use client";
// Where bills die, committee by committee, in the comparison session: x is the share of referred
// bills that stopped in a committee, y the share that died there with no recorded vote (a subset), and the dot's
// area is the number of bills referred. One ink for every dot (identity is the label, not a
// color), and House and Senate side by side as two panels on one shared scale, so the chambers
// are compared without a color that could read as a party. The sortable table below is the
// text alternative with the same numbers.
import { useCallback } from "react";
import type { Committees } from "@/lib/contract";
import { rateWithCount } from "@/lib/format";
import { PlotFigure } from "../PlotFigure";

const INK = "#334155"; // slate-700
const MUTED = "#64748b"; // slate-500
const SURFACE = "#ffffff";

type Point = {
  name: string;
  chamber: string;
  kill: number;
  noVote: number;
  referred: number;
  killed: number;
  noVoteDeaths: number;
  money: boolean;
};

export function CommitteeScatter({ committees, label }: { committees: Committees["committees"]; label: string }) {
  const build = useCallback(
    (Plot: typeof import("@observablehq/plot"), width: number) => {
      const points: Point[] = committees.flatMap((c) =>
        c.comparison && c.comparison.kill_rate !== null && c.comparison.no_vote_death_rate !== null
          ? [
              {
                name: c.name,
                chamber: c.chamber,
                kill: c.comparison.kill_rate,
                noVote: c.comparison.no_vote_death_rate,
                referred: c.comparison.n_bills_referred,
                killed: c.comparison.n_killed,
                noVoteDeaths: c.comparison.n_no_vote_deaths,
                money: c.is_money_committee,
              },
            ]
          : [],
      );
      const narrow = width < 560;
      const pct = (v: number) => `${Math.round(v * 100)}%`;
      const maxX = Math.max(0.1, ...points.map((p) => p.kill)) * 1.1;
      const maxY = Math.max(0.05, ...points.map((p) => p.noVote)) * 1.2;
      return {
        width,
        height: narrow ? 520 : 320,
        marginLeft: 44,
        marginRight: 24,
        marginBottom: 40,
        marginTop: 28,
        style: {
          fontFamily: "var(--font-inter), system-ui, sans-serif",
          fontSize: "12px",
          color: MUTED,
        },
        // Phones stack the panels; wider screens put them side by side.
        // The panel names are written inside each panel (below), not on a facet axis, which a
        // phone's width would clip.
        ...(narrow ? { fy: { axis: null, padding: 0.12 } } : { fx: { axis: null, padding: 0.08 } }),
        x: {
          domain: [0, maxX],
          label: "Stopped in committee →",
          tickFormat: pct,
          ticks: 4,
          grid: true,
        },
        y: {
          domain: [0, maxY],
          label: "↑ Died with no recorded vote",
          tickFormat: pct,
          ticks: 4,
          grid: true,
        },
        r: { range: [3, 16] },
        marks: [
          Plot.frame({ stroke: "#e2e8f0" }),
          Plot.text(["House", "Senate"], {
            ...(narrow ? { fy: (d: string) => d } : { fx: (d: string) => d }),
            text: (d: string) => d,
            frameAnchor: "top-left",
            dx: 8,
            dy: 8,
            fill: "#0f172a",
            fontSize: 12,
            fontWeight: 600,
          }),
          Plot.dot(points, {
            x: "kill",
            y: "noVote",
            r: "referred",
            ...(narrow ? { fy: "chamber" } : { fx: "chamber" }),
            fill: INK,
            fillOpacity: 0.55,
            stroke: SURFACE,
            strokeWidth: 2,
          }),
          // Selective labels: the money committees, where many fiscal bills end.
          Plot.text(
            points.filter((p) => p.money),
            {
              x: "kill",
              y: "noVote",
              ...(narrow ? { fy: "chamber" } : { fx: "chamber" }),
              text: "name",
              dy: -24,
              fill: "#1e293b",
              fontSize: 11,
            },
          ),
          Plot.tip(
            points,
            Plot.pointer({
              x: "kill",
              y: "noVote",
              ...(narrow ? { fy: "chamber" } : { fx: "chamber" }),
              title: (p: Point) =>
                `${p.chamber} ${p.name}\n${p.referred} bills referred\nStopped in committee: ${rateWithCount(p.kill, p.killed, p.referred)}\nNo recorded vote: ${rateWithCount(p.noVote, p.noVoteDeaths, p.referred)}`,
              maxRadius: 24,
            }),
          ),
        ],
      };
    },
    [committees],
  );
  return <PlotFigure build={build} label={label} height={320} />;
}
