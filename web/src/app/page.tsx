import { BillTable } from "@/components/BillTable";
import { byChance, PAGE_SIZE } from "@/lib/sort";
import { UpdatedAgo } from "@/components/Freshness";
import { getIndex, getMeta, getStatus } from "@/lib/data";
import { formatDate } from "@/lib/format";

export default async function Home() {
  const [index, meta, status] = await Promise.all([getIndex(), getMeta(), getStatus()]);
  const { counts } = meta;
  // Stage filter options: the stages present in the data, with the labels the pipeline wrote.
  const stages = [...new Map(index.bills.map((b) => [b.stage, b.stage_label])).entries()]
    .sort(([a], [b]) => a - b)
    .map(([value, label]) => ({ value, label }));
  return (
    <>
      <section className="mb-6 space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">
          Which {meta.session_year} Virginia bills will become law?
        </h1>
        <p className="max-w-prose text-slate-700">
          Every House and Senate bill gets a probability of becoming law, updated as it moves.
        </p>
        <p className="text-sm text-slate-600 tabular-nums">
          {counts.bills} bills · {counts.open} open · {counts.bills - counts.open} decided · events
          through {formatDate(meta.data_through_date)} ·{" "}
          <UpdatedAgo
            generatedAtUtc={status.generated_at_utc}
            staleAfterMinutes={status.stale_after_minutes}
          />
        </p>
      </section>
      <BillTable
        firstRows={[...index.bills].sort(byChance).slice(0, PAGE_SIZE)}
        total={index.bills.length}
        stages={stages}
      />
    </>
  );
}
