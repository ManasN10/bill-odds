-- Model:   dim_session
-- Grain:   one row per regular session in config/session_calendar.yaml
-- Keys:    unique (session_code)
-- Inputs:  config.sessions, config.session_dates, stg_history_unified
-- Leakage: last_chamber_action_date and data_through_date are hindsight about the whole
--          session (for the live one, data_through_date is roughly "now"); has_estimated_dates
--          marks sessions with estimated dates (the live one, and closed ones whose governor
--          deadline is computed), so it identifies era. All three are labels-only and must
--          never become features (D-29). Calendar dates are scheduled dates known in advance,
--          except realized ones taken from History: adjournment_date and
--          governor_action_deadline for 2020 and 2021, reconvened_date for 2021, and
--          special_session_adjournment (2021 only). Those describe what happened, so features
--          and backtest checkpoints must not read them. They read scheduled_adjournment_date,
--          the end printed on day 1 (config `scheduled_adjournment` where it differs from the
--          realized end, else adjournment_sine_die) (D-43, D-46).
--
-- The session's calendar pivoted to one column per deadline, plus its political context.
-- In an as-of replay (dbt var asof_date: replay tests, and the live build under D-50; never the training warehouse) later sessions are dropped and the
-- replayed session's data_through_date is the replay day.

-- [1] What: one column per named date. | Why: label code compares event dates to deadlines.
--     | Edge cases: a date missing from config stays NULL (e.g. 2021 has no committee deadline).
WITH dates AS (
    SELECT
        session_code,
        max(date_value) FILTER (WHERE date_name = 'day_1')                      AS day_1,
        max(date_value) FILTER (WHERE date_name = 'bill_filing_deadline')       AS bill_filing_deadline,
        max(date_value) FILTER (WHERE date_name = 'crossover')                  AS crossover_date,
        max(date_value) FILTER (WHERE date_name = 'committee_action_deadline')  AS committee_action_deadline,
        max(date_value) FILTER (WHERE date_name = 'adjournment_sine_die')       AS adjournment_date,
        max(date_value) FILTER (WHERE date_name = 'governor_action_deadline')   AS governor_action_deadline,
        max(date_value) FILTER (WHERE date_name = 'reconvened_session')         AS reconvened_date,
        max(date_value) FILTER (WHERE date_name = 'special_session_adjournment') AS special_session_adjournment,
        max(date_value) FILTER (WHERE date_name = 'scheduled_adjournment')      AS scheduled_adjournment,
        max(date_value) FILTER (WHERE date_name = 'schedule_revised_on')        AS schedule_revised_on,
        max(date_value) FILTER (WHERE date_name = 'revised_adjournment')        AS revised_adjournment,
        max(date_value) FILTER (WHERE date_name = 'reconvened_return_deadline') AS reconvened_return_deadline,
        max(date_value) FILTER (WHERE date_name = 'carryover_action_deadline')  AS carryover_action_deadline,
        max(date_value) FILTER (WHERE date_name = 'final_outcomes_settled')     AS final_outcomes_settled,
        bool_or(date_status = 'estimated')                                     AS has_estimated_dates
    FROM {{ source('config', 'sessions') }} AS cs
    LEFT JOIN {{ source('config', 'session_dates') }} AS sd USING (session_code)
    GROUP BY session_code
),

-- [2] What: the last date either chamber acted on any bill before September, from the data.
--     | Why: 2021's regular session ran on as Special Session I past its printed adjournment,
--       and 2022's continued bills were finished in a summer special session, so a bill can
--       still move after every config deadline. The label code dates such a bill's implicit
--       death to this day (D-37). | Edge cases: governor rows (marker G or '') are excluded;
--       the September cut leaves out the fall carryover deadline actions.
floor_end AS (
    SELECT session_code, max(event_date) AS last_chamber_action_date
    FROM {{ ref('stg_history_unified') }}
    WHERE marker IN ('H', 'S')
      AND event_date < (SELECT make_date(CAST(left(session_code, 4) AS INTEGER), 9, 1))
    GROUP BY session_code
),

-- [3] What: the latest date the warehouse has any evidence for, per session.
--     | Why: a live bill is not dead until its deadline has passed in the data; labels compare
--       deadlines with this date instead of the wall clock, so rebuilding on another day gives
--       the same result. | Edge cases: provisional events count; the fall carryover actions
--       of the prior year count too (they are in the odd-year record).
data_through AS (
    SELECT session_code, max(event_date) AS data_through_date
    FROM {{ ref('stg_history_unified') }}
    GROUP BY session_code
)

SELECT
    s.session_code,
    CAST(s.session_year AS INTEGER)                                AS session_year,
    s.session_kind,
    CAST(s.scheduled_length_days AS INTEGER)                       AS scheduled_length_days,
    CAST(s.can_continue_bills AS BOOLEAN)                          AS can_continue_bills,
    s.house_majority,
    s.senate_majority,
    s.governor_party,
    CAST(s.is_unified_government AS BOOLEAN)                       AS is_unified_government,
    d.day_1,
    d.bill_filing_deadline,
    d.crossover_date,
    d.committee_action_deadline,
    d.adjournment_date,
    coalesce(d.scheduled_adjournment, d.adjournment_date)          AS scheduled_adjournment_date,
    -- a mid-session change of schedule, public from schedule_revised_on (2021, D-49); features
    -- read it only on or after that day (macro scheduled_end_as_of)
    d.schedule_revised_on,
    d.revised_adjournment                                          AS revised_adjournment_date,
    d.governor_action_deadline,
    d.reconvened_date,
    d.special_session_adjournment,
    d.reconvened_return_deadline,
    d.carryover_action_deadline,
    d.final_outcomes_settled,
    d.has_estimated_dates,
    f.last_chamber_action_date,
{%- if var('asof_date') %}
    -- As-of replay: the replayed session's data runs to the end of asof_date, action or not,
    -- just as the live session's data runs to the latest fetch.
    CASE WHEN s.session_year = {{ asof_session_year() }} THEN DATE '{{ var("asof_date") }}'
         ELSE t.data_through_date END                              AS data_through_date
{%- else %}
    t.data_through_date
{%- endif %}
FROM {{ source('config', 'sessions') }} AS s
JOIN dates AS d USING (session_code)
LEFT JOIN floor_end AS f USING (session_code)
LEFT JOIN data_through AS t USING (session_code)
{% if var('asof_date') %}
-- As-of replay (tests/test_leakage.py): sessions that had not begun by asof_date do not exist
-- yet, so the replayed session is the newest one, the "live" session of label_bill_outcome.
WHERE s.session_year <= {{ asof_session_year() }}
{% endif %}
