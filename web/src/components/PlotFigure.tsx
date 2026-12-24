"use client";
// The one wrapper for Observable Plot, the site's only chart library (D-12). Plot is imported
// in the browser after the page has rendered, so it never weighs on the first load: the text
// and the table alternative are already on the page, and the chart is an addition to them.
// `build` receives the Plot module and the container width, and returns the figure options.
import { useEffect, useRef, useState } from "react";

type PlotModule = typeof import("@observablehq/plot");

export function PlotFigure({
  build,
  label,
  height,
}: {
  build: (plot: PlotModule, width: number) => Parameters<PlotModule["plot"]>[0];
  label: string;
  height: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    let active = true;
    let figure: Element | null = null;
    const draw = (plot: PlotModule) => {
      figure?.remove();
      figure = plot.plot(build(plot, el.clientWidth));
      // The container is role="img" with the label, so the SVG adds nothing for a screen
      // reader. Plot labels some groups (aria-label="frame") without a role, which WCAG
      // forbids (axe: aria-prohibited-attr); hide the SVG and keep each mark's name as data-mark
      // (tests find the axis labels by it).
      figure.setAttribute("aria-hidden", "true");
      figure.querySelectorAll("[aria-label]").forEach((n) => {
        n.setAttribute("data-mark", n.getAttribute("aria-label")!);
        n.removeAttribute("aria-label");
      });
      el.append(figure);
    };
    let observer: ResizeObserver | null = null;
    import("@observablehq/plot")
      .then((plot) => {
        if (!active) return;
        draw(plot);
        let last = el.clientWidth;
        observer = new ResizeObserver(() => {
          if (Math.abs(el.clientWidth - last) > 8) {
            last = el.clientWidth;
            draw(plot);
          }
        });
        observer.observe(el);
      })
      .catch(() => active && setFailed(true));
    return () => {
      active = false;
      observer?.disconnect();
      figure?.remove();
    };
  }, [build]);
  // The chart is decorative for assistive technology: the summary and table say the same.
  return (
    <div ref={ref} role="img" aria-label={label} style={{ minHeight: height }} className="w-full">
      {failed && <p className="text-sm text-slate-600">The chart could not be loaded; the table below has the same data.</p>}
    </div>
  );
}
