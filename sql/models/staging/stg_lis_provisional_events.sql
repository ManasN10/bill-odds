-- Model:   stg_lis_provisional_events
-- Grain:   one row per (session_code, bill_number, marker, event_date, action_text) first seen
--          in an hourly Bills.csv version and not yet covered by History.csv
-- Keys:    unique (session_code, bill_number, marker, event_date, action_text)
-- Inputs:  bronze.bills (hourly-versioned for the live session), stg_lis_history
-- Leakage: each event carries first_seen_utc, the fetch time of the first version that showed
--          it; a version is what LIS published at that hour, so it is point-in-time knowledge.
--
-- History.csv is refreshed nightly; Bills.csv hourly. Same-day actions therefore first appear
-- as Bills.csv "last action" fields. Phase 1 keeps every hourly version of Bills.csv for the
-- live session, so consecutive versions reveal each new last action as it happens (D-36).
-- These are *provisional*: History replaces them once it catches up.
--
-- Invariant 1 note: Last_*_action fields are current-state and never features for history.
-- Here they are read version by version, each as of its own fetch time, and only for the
-- versioned live session, so they are dated observations, not hindsight.

-- [1] What: every (version, chamber) last action with a date, from versioned sessions only.
--     | Why: a closed session has one Bills.csv version, whose last actions are hindsight.
--     | Edge cases: blank actions or dates are skipped; the governor and conference columns use
--       markers G and C like History.
WITH versioned AS (
    SELECT *
    FROM {{ source('bronze', 'bills') }}
    WHERE session_code IN (
        SELECT session_code FROM {{ source('bronze', 'bills') }}
        GROUP BY session_code HAVING count(DISTINCT fetched_at_utc) > 1
           OR session_code = (SELECT max(session_code) FROM {{ source('config', 'sessions') }})
    )
),
-- [1b] What: the House, Senate, governor and conference last actions of each version as rows.
--     | Why: each becomes one candidate event. | Edge cases: see [1].
last_actions AS (
    SELECT session_code, trim(bill_id) AS bill_number, fetched_at_utc, 'H' AS marker,
           last_house_action_date AS event_date, last_house_action AS action_text
    FROM versioned
    UNION ALL
    SELECT session_code, trim(bill_id), fetched_at_utc, 'S',
           last_senate_action_date, last_senate_action
    FROM versioned
    UNION ALL
    SELECT session_code, trim(bill_id), fetched_at_utc, 'C',
           last_conference_action_date, last_conference_action
    FROM versioned
    UNION ALL
    SELECT session_code, trim(bill_id), fetched_at_utc, 'G',
           last_governor_action_date, last_governor_action
    FROM versioned
),

-- [2] What: keep the first version in which each distinct action appeared.
--     | Why: an action stays in the last-action field for many hours; it is one event.
--     | Edge cases: the same text on two dates is two events (the date is in the key).
first_seen AS (
    SELECT
        session_code, bill_number, marker, event_date, trim(action_text) AS action_text,
        min(fetched_at_utc) AS first_seen_utc
    FROM last_actions
    WHERE event_date IS NOT NULL AND nullif(trim(action_text), '') IS NOT NULL
    GROUP BY ALL
),

-- [3] What: the last date History covers for each bill.
--     | Why: History is nightly and complete for every date it includes, so any provisional
--       event on or before that date is already in History (under History's wording, which
--       differs from Bills.csv's, so a text match would miss it). | Edge cases: a bill with
--       no History rows keeps all its provisional events.
history_cover AS (
    SELECT session_code, bill_number, max(event_date) AS history_through
    FROM {{ ref('stg_lis_history') }}
    GROUP BY ALL
)

-- [4] What: provisional events dated after History's coverage for the bill.
--     | Why: History and Bills.csv overlap, and an event counted twice would distort every feature. | Edge cases: positions are
--       synthetic and sort after History's rows on the same date.
--     | As-of build (the live build, D-50): History is complete through the day it covers
--       (var history_cover_date, which is asof_date unless a dry run overrides the scoring
--       date), so for a bill History lists, every provisional event on or before that day is
--       one History dates differently or does not record; no training row has such events, so
--       they are dropped. Bills History does not list yet keep theirs (D-50 option b).
SELECT
    f.session_code,
    'lis_bills_provisional'                                        AS source,
    'lis_blob'                                                     AS source_era,
    f.session_code                                                 AS source_session_code,
    f.bill_number,
    f.event_date,
    1000000 + row_number() OVER (
        PARTITION BY f.session_code, f.bill_number
        ORDER BY f.event_date, f.first_seen_utc, f.marker, f.action_text
        ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)          AS source_position,
    f.marker,
    f.action_text,
    CAST(NULL AS VARCHAR)                                          AS source_refid,
    0                                                              AS n_continuation_rows,
    f.first_seen_utc
FROM first_seen AS f
LEFT JOIN history_cover AS h USING (session_code, bill_number)
{% if var('asof_date') %}
WHERE h.history_through IS NULL
   OR f.event_date > greatest(h.history_through, DATE '{{ var("history_cover_date") or var("asof_date") }}')
{% else %}
WHERE h.history_through IS NULL OR f.event_date > h.history_through
{% endif %}
