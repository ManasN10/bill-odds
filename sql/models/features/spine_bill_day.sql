-- Model:   spine_bill_day
-- Grain:   one row per (bill_key, snapshot_date): a day on which the bill gets a forecast
-- Keys:    unique (bill_key, snapshot_date)
-- Inputs:  dim_bill, label_bill_outcome, dim_session, fact_bill_event, fact_committee_stay
-- Leakage: the rows stop the day BEFORE resolution_date (snapshot_date < resolution_date). With
--          end-of-day semantics the snapshot on the resolution day already contains the
--          deciding event (the chapter, the "Left in", the passed deadline), so that row would
--          be trivially predictable and would inflate every metric (D-46). resolution_date
--          bounds rows only; it is never a column here or in feat_bill_day. Phase uses the
--          scheduled adjournment (D-43), never the realized one.
--          Training and live must see the same rows (leakage audit, D-46). Training labels
--          date a deadline death to the deadline, but live data shows it a day or two later
--          (the "Left in" row is recorded the next day). So a row is also dropped when, as of
--          the end of d and from events only, the bill is already dead by rule: its own
--          chamber has not passed it and d is on or after crossover, or it sits in a committee
--          whose scheduled deadline is d or earlier, or both chambers have passed it, it is
--          not enrolled, and d is on or after the governor's action deadline, the enrollment
--          cut-off (D-57). A bill continued to a special session whose end the calendar does
--          not know (2022) is exempt, because the label keeps it open until outcomes settle;
--          where the end is known (2021), the cut-off applies, as in the label.
--          And a row is dropped while the bill's
--          latest terminal event (PBI, continued, floor defeat, ...) is not yet undone by a
--          reopening event: live cannot know a reconsideration is coming, so training must not
--          keep those days only for the bills that were later reopened.
--
-- Rows per bill:
--   * prefile period (before day 1), prefiled bills only: the filing day, the day before day 1
--     (day 0, the "launch" checkpoint), and every 7th day before day 0 back to filing;
--   * from day 1 (or the day the bill first appears, if later): every day up to the day before
--     resolution, through the governor's action and the reconvened session;
--   * an unresolved live bill runs to dim_session.data_through_date, the last day the data
--     covers, never past it.
-- Scope: in-scope HB/SB (invariant 3). Carryovers already resolved before day 1 get no rows
-- (D-24); the two that were still alive on day 1 (2019 SB208, SB944) start on day 0.
-- LegiScan sessions (2016-2022) are included only when the dbt var include_legiscan_sessions
-- is true, after the overlap check passes (D-28, D-46).

-- [1] What: each in-scope bill with the first day it existed and its last forecast day.
--     | Why: the spine's row range. first_seen_date is the earlier of the introduction date and
--       the first event, because a few bills carry an event before their recorded introduction.
--     | Edge cases: a carryover still alive on day 1 (2019 SB208 and SB944, reported during the
--       2018 interim) becomes this session's bill on day 0, so its rows start there; its prior
--       year belongs to the previous session's record (D-24, D-46). last_day is capped at
--       data_through_date so a live bill never gets a row for a day the data has not reached;
--       an 'open' bill has no resolution_date.
WITH bills AS (
    SELECT
        b.bill_key, b.session_code, b.bill_number,
        CASE WHEN b.is_carryover THEN s.day_1 - 1
             ELSE least(coalesce(b.introduction_date, b.first_event_date),
                        coalesce(b.first_event_date, b.introduction_date))
        END                                                                  AS first_seen_date,
        least(coalesce(o.resolution_date - 1, s.data_through_date),
              s.data_through_date)                                           AS last_day,
        s.day_1, s.scheduled_adjournment_date, s.schedule_revised_on, s.revised_adjournment_date,
        s.reconvened_date, s.crossover_date, s.governor_action_deadline,
        s.special_session_adjournment
    FROM {{ ref('dim_bill') }} AS b
    JOIN {{ ref('label_bill_outcome') }} AS o ON o.bill_key = b.bill_key
    JOIN {{ ref('dim_session') }} AS s ON s.session_code = b.session_code
    WHERE b.is_in_scope
      -- coalesce: an open live carryover (NULL resolution) must keep its rows
      AND NOT (b.is_carryover AND coalesce(o.resolution_date < s.day_1, FALSE))
      AND ({{ 'TRUE' if var('include_legiscan_sessions') else 'FALSE' }} OR b.source = 'lis')
),

-- [2] What: prefile-period rows: filing day, day 0, and day 0 minus 7, 14, ... back to filing.
--     | Why: before day 1 little changes, so a weekly forecast is enough; a row for every day
--       since July would be thousands of near-identical rows (D-46). | Edge cases: the
--       filing day can coincide with a weekly day or day 0; [4] keeps one row per date.
prefile AS (
    SELECT bill_key, session_code, bill_number, first_seen_date AS snapshot_date,
           'filing' AS row_kind, 1 AS kind_rank
    FROM bills WHERE first_seen_date < day_1
    UNION ALL
    SELECT bill_key, session_code, bill_number, CAST(day_1 - 1 AS DATE), 'day_0', 2
    FROM bills WHERE first_seen_date < day_1
    UNION ALL
    SELECT bill_key, session_code, bill_number,
           CAST(day_1 - CAST(1 + 7 * k AS INTEGER) AS DATE), 'prefile_weekly', 3
    FROM (SELECT bill_key, session_code, bill_number, day_1,
                 unnest(generate_series(1, datediff('day', first_seen_date, day_1) // 7 + 1)) AS k
          FROM bills
          WHERE first_seen_date < day_1)
),

-- [3] What: one row per day from day 1 (or first appearance) to the last forecast day.
--     | Why: during and after the session things change daily. | Edge cases: a bill resolved
--       on its first day gets no daily rows; a bill whose last_day is before day 1 gets none.
daily AS (
    SELECT bill_key, session_code, bill_number, snapshot_date,
           CASE WHEN snapshot_date = first_seen_date THEN 'filing' ELSE 'daily' END AS row_kind,
           CASE WHEN snapshot_date = first_seen_date THEN 1 ELSE 4 END              AS kind_rank
    FROM (SELECT bill_key, session_code, bill_number, first_seen_date,
                 CAST(unnest(generate_series(CAST(greatest(first_seen_date, day_1) AS TIMESTAMP),
                                             CAST(last_day AS TIMESTAMP), INTERVAL 1 DAY))
                      AS DATE) AS snapshot_date
          FROM bills
          WHERE last_day >= greatest(first_seen_date, day_1))
),

-- [4] What: the as-of facts that decide whether a bill is already dead by rule on d:
--     the first day its own chamber passed it, its latest committee stay, and whether its
--     latest terminal event has been undone.
--     | Why: see the Leakage header; these read events dated <= d only. | Edge cases: a stay
--       is taken per entry day (the last one entered that day), so ASOF finds one row; a
--       reopening is "Reconsidered by", "Removed from the table" or any later M1-M3 milestone
--       (D-37.1), and a terminal event is any event with a terminal class.
origin_passed AS (
    SELECT bill_key, min(event_date) AS passed_date
    FROM {{ ref('fact_bill_event') }}
    WHERE milestone IN ('M2', 'M3', 'M4')
    GROUP BY bill_key
),

-- [4a] What: the first day the second chamber passed the bill, the first day it was enrolled
--     (M3, or a chapter), and the first day it was continued to a special session.
--     | Why: the enrollment cut-off test of [5] (D-57), read as of d by comparing each date
--       with d. | Edge cases: passage is per chamber marker, as in the label's progress CTE.
enrollment_state AS (
    SELECT e.bill_key,
           min(e.event_date) FILTER (WHERE e.event_type = 'passed_chamber'
                                       AND e.chamber <> b.chamber_of_origin) AS second_passed_date,
           min(e.event_date) FILTER (WHERE e.milestone IN ('M3', 'M4'))      AS enrolled_date,
           min(e.event_date) FILTER (WHERE e.event_type = 'continued_to_special_session')
                                                                            AS special_date
    FROM {{ ref('fact_bill_event') }} AS e
    JOIN {{ ref('dim_bill') }} AS b USING (bill_key)
    GROUP BY e.bill_key
),

-- [4b] What: per bill and entry day, the latest stay entered that day, with its exit and
--     scheduled deadline. | Why: the "in a committee past its deadline" test of [5], by ASOF
--     join on entry day. | Edge cases: one row per day, which the ASOF join needs.
stay_day AS (
    SELECT bill_key, entry_date,
           -- arg_max_null keeps an open stay's NULL exit (arg_max would skip it, see
           -- feat_bill_day [6])
           arg_max_null(exit_date, entry_seq)      AS exit_date,
           arg_max_null(stage_deadline, entry_seq) AS stage_deadline
    FROM {{ ref('fact_committee_stay') }}
    GROUP BY bill_key, entry_date
),

-- [4c] What: per bill and day, whether the day's last relevant event ends the bill (a terminal
--     event) or reopens it. | Why: the latest such day on or before d says whether the bill is
--     "terminated but not yet reopened" on d (Leakage header). | Edge cases: a later M1-M3
--     milestone counts as a reopening, as in the labels (D-37.1).
terminal_state AS (
    SELECT bill_key, event_date,
           arg_max(terminal_class IS NOT NULL, event_seq) AS is_terminated
    FROM {{ ref('fact_bill_event') }}
    WHERE terminal_class IS NOT NULL
       OR event_type IN ('reconsidered', 'removed_from_table')
       OR milestone IN ('M1', 'M2', 'M3')
    GROUP BY bill_key, event_date
),

-- [5] What: all candidate rows inside [first_seen_date, last_day], one per date, minus the
--     days on which the bill is already dead by rule as of d.
--     | Why: the bounds apply to every kind of row, and a date that is both "filing" and
--       "day_0" must appear once. | Edge cases: ties keep the lowest kind_rank (filing first);
--       the deadline day itself stays when the bill acted that day (floor votes on crossover);
--       a bill introduced after crossover by rule suspension (2018 HB1610) is not killed by
--       it, and a stay entered after its own deadline (the same bills) does not close them.
candidates AS (
    SELECT c.bill_key, c.session_code, c.bill_number, c.snapshot_date, c.row_kind
    FROM (SELECT * FROM prefile UNION ALL SELECT * FROM daily) AS c
    JOIN bills AS b USING (bill_key)
    LEFT JOIN origin_passed AS op ON op.bill_key = c.bill_key
    LEFT JOIN enrollment_state AS en ON en.bill_key = c.bill_key
    ASOF LEFT JOIN stay_day AS st
      ON st.bill_key = c.bill_key AND c.snapshot_date >= st.entry_date
    ASOF LEFT JOIN terminal_state AS ts
      ON ts.bill_key = c.bill_key AND c.snapshot_date >= ts.event_date
    WHERE c.snapshot_date >= b.first_seen_date AND c.snapshot_date <= b.last_day
      AND NOT (c.snapshot_date >= b.crossover_date AND b.first_seen_date < b.crossover_date
               AND (op.passed_date IS NULL OR op.passed_date > c.snapshot_date))
      AND NOT coalesce(st.entry_date IS NOT NULL AND st.entry_date <= st.stage_deadline
                       AND (st.exit_date IS NULL OR st.exit_date > c.snapshot_date)
                       AND st.stage_deadline <= c.snapshot_date, FALSE)
      AND NOT coalesce(ts.is_terminated, FALSE)
      AND NOT coalesce(c.snapshot_date >= b.governor_action_deadline
                       AND op.passed_date <= c.snapshot_date
                       AND en.second_passed_date <= c.snapshot_date
                       AND (en.enrolled_date IS NULL OR en.enrolled_date > c.snapshot_date)
                       AND (en.special_date IS NULL OR en.special_date > c.snapshot_date
                            OR b.special_session_adjournment IS NOT NULL), FALSE)
    QUALIFY row_number() OVER (PARTITION BY c.bill_key, c.snapshot_date
                               ORDER BY c.kind_rank
                               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
)

-- [6] What: the spine with its day count and phase. | Why: session_day and phase are the time
--     axis every feature and checkpoint uses. | Edge cases: session_day is 1 on day 1, <= 0
--     before it, and keeps counting after adjournment.
SELECT
    c.bill_key,
    c.session_code,
    c.bill_number,
    c.snapshot_date,
    b.first_seen_date,
    CAST(datediff('day', b.day_1, c.snapshot_date) + 1 AS INTEGER)           AS session_day,
    CASE
        WHEN c.snapshot_date < b.day_1                       THEN 'prefile'
        WHEN c.snapshot_date <= {{ scheduled_end_as_of('b', 'c.snapshot_date') }} THEN 'session'
        WHEN c.snapshot_date < b.reconvened_date             THEN 'governor'
        ELSE 'reconvened'
    END                                                                      AS phase,
    c.row_kind
FROM candidates AS c
JOIN bills AS b USING (bill_key)
