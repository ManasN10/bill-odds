// Where the session stands: the day count, the next deadlines and how fresh the data is.
// Dates that are still estimates carry an "est." badge, because the 2027 schedule is set by a
// procedural resolution on the first day (config/session_calendar.yaml marks each date).
import type { Meta, Status } from "@/lib/contract";
import { countdownText, formatDate, sessionDayText } from "@/lib/format";
import { UpdatedAgo } from "./Freshness";

type CalendarDate = Meta["calendar"][number];

function DateWithStatus({ d }: { d: CalendarDate }) {
  return (
    <span className="num whitespace-nowrap">
      {formatDate(d.date).replace(/, \d{4}$/, "")}
      {d.status !== "official" && (
        <abbr
          title="Estimated: the official date is set when the session opens"
          className="ml-1 rounded bg-amber-50 px-1 text-xs font-medium text-amber-900 no-underline ring-1 ring-amber-200"
        >
          est.
        </abbr>
      )}
    </span>
  );
}

export function SessionBar({ meta, status }: { meta: Meta; status: Status }) {
  const clock = meta.session_clock;
  const find = (key: string) => meta.calendar.find((c) => c.key === key);
  const day1 = find("day_1");
  const crossover = find("crossover");
  const adjournment = find("adjournment_sine_die");
  const items: { label: string; value: React.ReactNode }[] = [];
  if (clock.session_day <= 0 && day1) {
    items.push({
      label: "Session opens",
      value: (
        <>
          <DateWithStatus d={day1} /> <span className="text-slate-600">({countdownText(1 - clock.session_day)})</span>
        </>
      ),
    });
  } else {
    items.push({ label: "Session", value: <span className="num">{sessionDayText(clock)}</span> });
  }
  if (crossover) {
    items.push({
      label: "Crossover",
      value: (
        <>
          <DateWithStatus d={crossover} />{" "}
          <span className="text-slate-600">({countdownText(clock.days_to_crossover)})</span>
        </>
      ),
    });
  }
  if (adjournment) {
    items.push({
      label: "Adjournment",
      value: (
        <>
          <DateWithStatus d={adjournment} />{" "}
          <span className="text-slate-600">({countdownText(clock.days_to_adjournment)})</span>
        </>
      ),
    });
  }
  return (
    <section aria-label="Session calendar" className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-3">
      <dl className="grid grid-cols-1 gap-x-6 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-4">
        {items.map((i) => (
          <div key={i.label} className="flex flex-wrap items-baseline gap-x-2">
            <dt className="font-medium text-slate-600">{i.label}</dt>
            <dd>{i.value}</dd>
          </div>
        ))}
        <div className="flex flex-wrap items-baseline gap-x-2">
          <dt className="font-medium text-slate-600">Data</dt>
          <dd className="text-slate-800">
            <UpdatedAgo generatedAtUtc={status.generated_at_utc} staleAfterMinutes={status.stale_after_minutes} />
          </dd>
        </div>
      </dl>
    </section>
  );
}
