// The home page's three short lists (home.json): biggest 24-hour moves, today's dockets and new
// bills. Server-rendered. Each list says plainly why it is empty, so an empty box never looks
// like a broken page.
import Link from "next/link";
import type { Home, Meta } from "@/lib/contract";
import { formatChange, formatDate, formatPercent } from "@/lib/format";

const SHOWN = 8;

function Card({ id, title, children }: { id: string; title: React.ReactNode; children: React.ReactNode }) {
  return (
    <section aria-labelledby={id} className="rounded-lg border border-slate-200 p-4">
      <h2 id={id} className="mb-3 text-base font-semibold">
        {title}
      </h2>
      {children}
    </section>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return <p className="text-sm text-slate-600">{children}</p>;
}

function More({ n }: { n: number }) {
  return n > 0 ? <p className="mt-2 text-sm text-slate-600 num">and {n} more</p> : null;
}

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

export function HomeLists({ home, meta }: { home: Home; meta: Meta }) {
  const beforeSession = meta.session_clock.session_day <= 0;
  const opens = meta.calendar.find((c) => c.key === "day_1");
  const opensText = opens ? ` on ${formatDate(opens.date).replace(/, \d{4}$/, "")}` : "";
  return (
    <div className="grid grid-cols-1 items-start gap-4 md:grid-cols-3">
      <Card id="movers-heading" title="Biggest moves in 24 hours">
        {home.movers.length === 0 ? (
          <Empty>
            {beforeSession
              ? `Forecasts update weekly until the session opens${opensText}, so there are no 24-hour moves yet.`
              : "No forecast moved by a point or more in the last 24 hours."}
          </Empty>
        ) : (
          <ul className="space-y-3">
            {home.movers.slice(0, SHOWN).map((m) => (
              <li key={m.bill_number} className="text-sm">
                <div className="flex items-baseline justify-between gap-2">
                  <span>
                    <BillLink number={m.bill_number} title={m.title_short} />
                  </span>
                  <Chance p={m.p_law} />
                </div>
                <p className="mt-0.5 text-slate-600">
                  <span className="pct font-medium text-slate-800">{formatChange(m.change_24h)}</span>
                  {m.latest_action && (
                    <>
                      {" "}
                      after: {m.latest_action.text} <span className="num">({formatDate(m.latest_action.date)})</span>
                    </>
                  )}
                </p>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card id="docket-heading" title={<>On a docket today, <span className="num font-normal text-slate-700">{formatDate(home.docket_date).replace(/, \d{4}$/, "")}</span></>}>
        {home.on_docket.length === 0 ? (
          <Empty>
            {beforeSession
              ? `Committees start meeting after the session opens${opensText}.`
              : "No bills are on a committee docket today."}
          </Empty>
        ) : (
          <>
            <ul className="space-y-3">
              {home.on_docket.slice(0, SHOWN).map((d) => (
                <li key={d.bill_number} className="text-sm">
                  <div className="flex items-baseline justify-between gap-2">
                    <span>
                      <BillLink number={d.bill_number} title={d.title_short} />
                    </span>
                    <Chance p={d.p_law} />
                  </div>
                  <p className="mt-0.5 text-slate-600">
                    {d.committee.chamber} {d.committee.name}
                  </p>
                </li>
              ))}
            </ul>
            <More n={home.on_docket.length - SHOWN} />
          </>
        )}
      </Card>

      <Card id="new-heading" title="New this week">
        {home.new_bills.length === 0 ? (
          <Empty>No bills were filed in the past 7 days.</Empty>
        ) : (
          <>
            <ul className="space-y-3">
              {home.new_bills.slice(0, SHOWN).map((n) => (
                <li key={n.bill_number} className="text-sm">
                  <div className="flex items-baseline justify-between gap-2">
                    <span>
                      <BillLink number={n.bill_number} title={n.title_short} />
                    </span>
                    <Chance p={n.p_law} />
                  </div>
                  <p className="mt-0.5 text-slate-600">
                    Filed <span className="num">{formatDate(n.first_seen)}</span>
                  </p>
                </li>
              ))}
            </ul>
            <More n={home.new_bills.length - SHOWN} />
          </>
        )}
      </Card>
    </div>
  );
}
