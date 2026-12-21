-- Model:   label_stage_timeline
-- Grain:   one row per (bill_key, milestone) the bill reached
-- Keys:    unique (bill_key, milestone)
-- Inputs:  fact_bill_event, dim_bill, label_bill_outcome
-- Leakage: label table. reached_date is when the milestone happened; a feature or target for
--          snapshot d may use it only when reached_date <= d (stage targets look forward).
--
-- Milestones (D-01, glossary):
--   M1 reported by a committee of the chamber of origin
--   M2 passed the chamber of origin
--   M3 passed both chambers in the same form (enrolled)
--   M4 enacted (chapter assigned)

-- [1] What: the first M1 and M2 events in the chamber of origin, and the first enrolment.
--     | Why: a second-chamber committee report is not M1, and second-chamber passage is not M2
--       (seed notes on the M1 and M2 rows). | Edge cases: the first event wins even if the
--       bill later dies; reversal does not un-reach a milestone.
WITH events AS (
    SELECT e.bill_key, e.event_date, e.event_seq, e.milestone, e.chamber, b.chamber_of_origin
    FROM {{ ref('fact_bill_event') }} AS e
    JOIN {{ ref('dim_bill') }} AS b USING (bill_key)
    WHERE b.is_in_scope AND e.milestone IN ('M1', 'M2', 'M3')
),
-- [1b] What: the first M1 and M2 in the chamber of origin and the first M3 anywhere. | Why: see
--     [1]. | Edge cases: ties on a date break on event_seq.
m123 AS (
    SELECT bill_key, milestone, event_date AS reached_date, event_seq AS reached_event_seq
    FROM events
    WHERE milestone = 'M3' OR chamber = chamber_of_origin
    QUALIFY row_number() OVER (PARTITION BY bill_key, milestone ORDER BY event_date, event_seq
                               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
),

-- [2] What: M4 from the outcome label. | Why: enactment must agree with `enacted`, which
--     applies the last-terminal-event rule (D-27). | Edge cases: dated to the resolution date.
m4 AS (
    SELECT bill_key, 'M4' AS milestone, resolution_date AS reached_date,
           terminal_event_seq AS reached_event_seq
    FROM {{ ref('label_bill_outcome') }}
    WHERE enacted = 1
)

SELECT bill_key, milestone, reached_date, CAST(reached_event_seq AS INTEGER) AS reached_event_seq
FROM m123
UNION ALL
SELECT bill_key, milestone, reached_date, CAST(reached_event_seq AS INTEGER)
FROM m4
