// The home page's three short lists (home.json): biggest 24-hour moves, today's dockets and new
// bills. Server-rendered. Each list says plainly why it is empty. Empty lists are stacked in one
// narrow column and a list with bills takes the rest of the width, so the desktop layout never
// leaves a tall blank area beside a long list.
import Link from "next/link";
import type { Home, Meta } from "@/lib/contract";
import { formatChange, formatDate, formatPercent } from "@/lib/format";

const SHOWN = 5;

type List = { id: string; title: React.ReactNode; items: React.ReactNode[]; empty: string };

function BillLink({ number, title }: { number: string; title: string }) {
  return (
    <>
      <Link href={`/bill/${number}`} className="font-semibold underline-offset-2 hover:underline">
        {number}
      </Link>{" "}
      <span className="text-slate-800">{title}</span>
    </>
  );
}

function Chance({ p }: { p: number | null }) {
  return p === null ? null : (
    <span className="pct shrink-0 font-semibold" aria-label={`${formatPercent(p)} chance of becoming law`}>
      {formatPercent(p)}
    </span>
  );
}

function Item({ number, title, p, children }: { number: string; title: string; p: number | null; children: React.ReactNode }) {
  return (
    <li className="text-sm">
      <div className="flex items-baseline justify-between gap-2">
        <span>
          <BillLink number={number} title={title} />
        </span>
        <Chance p={p} />
      </div>
      <p className="mt-0.5 text-slate-600">{children}</p>
    </li>
  );
}

function Card({ list, wide }: { list: List; wide: boolean }) {
  const grid = wide ? "grid gap-x-6 gap-y-3 sm:grid-cols-2" : "space-y-3";
  const rest = list.items.slice(SHOWN);
  return (
    <section aria-labelledby={list.id} className={`rounded-lg border border-slate-200 p-4 ${wide ? "md:col-span-2" : ""}`}>
      <h2 id={list.id} className="mb-3 text-base font-semibold">
        {list.title}
      </h2>
      {list.items.length === 0 ? (
        <p className="text-sm text-slate-600">{list.empty}</p>
      ) : (
        <>
          <ul className={grid}>{list.items.slice(0, SHOWN)}</ul>
          {rest.length > 0 && (
            <details className="group mt-3">
              <summary className="cursor-pointer text-sm font-medium underline">
                <span className="group-open:hidden">Show all {list.items.length}</span>
                <span className="hidden group-open:inline">Show fewer</span>
              </summary>
              <ul className={`${grid} mt-3`}>{rest}</ul>
            </details>
          )}
        </>
      )}
    </section>
  );
}

export function HomeLists({ home, meta }: { home: Home; meta: Meta }) {
  const beforeSession = meta.session_clock.session_day <= 0;
  const opens = meta.calendar.find((c) => c.key === "day_1");
  const opensText = opens ? ` on ${formatDate(opens.date).replace(/, \d{4}$/, "")}` : "";
  const lists: List[] = [
    {
      id: "movers-heading",
      title: "Biggest moves in 24 hours",
      empty: beforeSession
        ? `Forecasts update weekly until the session opens${opensText}, so there are no 24-hour moves yet.`
        : "No forecast moved by a point or more in the last 24 hours.",
      items: home.movers.map((m) => (
        <Item key={m.bill_number} number={m.bill_number} title={m.title_short} p={m.p_law}>
          <span className="pct font-medium text-slate-800">{formatChange(m.change_24h)}</span>
          {m.latest_action && (
            <>
              {" "}
              latest action: {m.latest_action.text} <span className="num">({formatDate(m.latest_action.date)})</span>
            </>
          )}
        </Item>
      )),
    },
    {
      id: "docket-heading",
      title: (
        <>
          On a docket today, <span className="num font-normal text-slate-700">{formatDate(home.docket_date).replace(/, \d{4}$/, "")}</span>
        </>
      ),
      empty: beforeSession ? `Committees start meeting after the session opens${opensText}.` : "No bills are on a committee docket today.",
      items: home.on_docket.map((d) => (
        <Item key={d.bill_number} number={d.bill_number} title={d.title_short} p={d.p_law}>
          {d.committee.chamber} {d.committee.name}
        </Item>
      )),
    },
    {
      id: "new-heading",
      title: "New this week",
      empty: "No bills were filed in the past 7 days.",
      items: home.new_bills.map((n) => (
        <Item key={n.bill_number} number={n.bill_number} title={n.title_short} p={n.p_law}>
          Filed <span className="num">{formatDate(n.first_seen)}</span>
        </Item>
      )),
    },
  ];
  const full = lists.filter((l) => l.items.length > 0);
  const empty = lists.filter((l) => l.items.length === 0);
  if (full.length === 0 || empty.length === 0) {
    return (
      <div className="grid grid-cols-1 items-start gap-4 md:grid-cols-3">
        {lists.map((l) => (
          <Card key={l.id} list={l} wide={false} />
        ))}
      </div>
    );
  }
  // One list with bills: it spans two columns, its items in two columns; the empty ones stack.
  return (
    <div className="grid grid-cols-1 items-start gap-4 md:grid-cols-3">
      {full.map((l) => (
        <Card key={l.id} list={l} wide={full.length === 1} />
      ))}
      <div className="space-y-4">
        {empty.map((l) => (
          <Card key={l.id} list={l} wide={false} />
        ))}
      </div>
    </div>
  );
}
