import { BillTable } from "@/components/BillTable";
import { HomeLists } from "@/components/HomeLists";
import { SessionBar } from "@/components/SessionBar";
import { getHome, getIndex, getMeta, getStatus } from "@/lib/data";
import { formatDate } from "@/lib/format";
import { byChance, PAGE_SIZE } from "@/lib/sort";

export default async function Home() {
  const [index, meta, status, home] = await Promise.all([getIndex(), getMeta(), getStatus(), getHome()]);
  const { counts } = meta;
  const decided = counts.bills - counts.open - counts.awaiting_record;
  // Stage filter options: the stages present in the data, with the labels the pipeline wrote.
  const stages = [...new Map(index.bills.map((b) => [b.stage, b.stage_label])).entries()]
    .sort(([a], [b]) => a - b)
    .map(([value, label]) => ({ value, label }));
  return (
    <div className="space-y-6">
      <section className="space-y-2">
        <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">
          Which {meta.session_year} Virginia bills will become law?
        </h1>
        <p className="max-w-prose text-slate-700">
          Every House and Senate bill gets a probability of becoming law, updated as it moves.
        </p>
        <p className="text-sm text-slate-600 num">
          {counts.bills} bills · {counts.open} with a forecast
          {counts.awaiting_record > 0 && <> · {counts.awaiting_record} awaiting official record</>} · {decided} decided ·
          events through {formatDate(meta.data_through_date)}
        </p>
      </section>
      <SessionBar meta={meta} status={status} />
      <BillTable firstRows={[...index.bills].sort(byChance).slice(0, PAGE_SIZE)} total={index.bills.length} stages={stages}>
        <HomeLists home={home} meta={meta} />
      </BillTable>
    </div>
  );
}
