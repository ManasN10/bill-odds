// The four steps to becoming law, with the model's chance of clearing each one. The chances are
// conditional: each assumes the bill got through the steps before it, which is why they are
// often high late in the path even when the overall chance is low. The overall chance is their
// product (the hero's number), kept within 0.5% and 99.5% like every published chance, so a
// long shot whose steps multiply to less than 0.5% is shown at the floor; the sentence below
// says so rather than claim a product the reader cannot reproduce.
import type { BillDetail } from "@/lib/contract";
import { formatPercent } from "@/lib/format";

const OTHER = { House: "Senate", Senate: "House" } as const;

type Step = { key: "p1" | "p2" | "p3" | "p4"; label: string; stage: number };

function steps(chamber: BillDetail["chamber"]): Step[] {
  return [
    { key: "p1", stage: 1, label: "Reported from its committee" },
    { key: "p2", stage: 2, label: `Passes the ${chamber}` },
    { key: "p3", stage: 3, label: `Passes the ${OTHER[chamber]}, both on the same text` },
    { key: "p4", stage: 4, label: "Becomes law (the governor signs, or does not veto)" },
  ];
}

const FLOOR = 0.005; // model/calibrate.py CLIP

/** The product of the chances still ahead, as the model multiplies them. */
export function stageProduct(probs: NonNullable<BillDetail["stage_probabilities"]>): number {
  return [probs.p1, probs.p2, probs.p3, probs.p4].reduce<number>((acc, p) => (p === null ? acc : acc * p), 1);
}

export function StageFunnel({ bill }: { bill: BillDetail }) {
  const probs = bill.stage_probabilities;
  const resolved = bill.p_law === null;
  const atFloor = probs !== null && !resolved && stageProduct(probs) < FLOOR;
  return (
    <section aria-labelledby="funnel-heading" className="space-y-3">
      <h2 id="funnel-heading" className="text-lg font-semibold">
        The path to becoming law
      </h2>
      <ol className="space-y-2">
        {steps(bill.chamber).map((s, i) => {
          const cleared = bill.stage >= s.stage;
          const p = probs?.[s.key] ?? null;
          return (
            <li
              key={s.key}
              className={`flex items-center justify-between gap-3 rounded-md border px-3 py-2 ${
                cleared ? "border-emerald-200 bg-emerald-50" : "border-slate-200"
              }`}
            >
              <span className="flex items-baseline gap-2">
                <span className="num w-5 text-sm text-slate-500" aria-hidden="true">
                  {i + 1}
                </span>
                <span>{s.label}</span>
              </span>
              <span className="pct shrink-0 text-sm">
                {cleared ? (
                  <span className="font-medium text-emerald-900">
                    <span aria-hidden="true">✓ </span>Done
                  </span>
                ) : p !== null && !resolved ? (
                  <span>
                    <span className="font-semibold">{formatPercent(p)}</span>
                    <span className="sr-only"> chance of this step, if it gets here</span>
                  </span>
                ) : (
                  <span className="text-slate-500">
                    {bill.status === "awaiting_record" ? "awaiting record" : resolved ? "—" : "not estimated"}
                  </span>
                )}
              </span>
            </li>
          );
        })}
      </ol>
      {probs && !resolved ? (
        <p className="max-w-prose text-sm text-slate-600">
          Each step&rsquo;s chance assumes the bill clears the steps before it.{" "}
          {atFloor
            ? `Multiplied together they give less than 0.5%; the site shows any chance that low as ${formatPercent(bill.p_law!)}.`
            : `Multiplied together they give the overall chance of ${formatPercent(bill.p_law!)}.`}
        </p>
      ) : (
        !resolved && (
          <p className="max-w-prose text-sm text-slate-600">
            This forecast is a single rate for bills at the same stage, so there are no step-by-step chances.
          </p>
        )
      )}
    </section>
  );
}
