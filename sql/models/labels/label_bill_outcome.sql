-- Model:   label_bill_outcome
-- Grain:   one row per in-scope bill (HB/SB, not a budget bill), carryovers included
-- Keys:    unique (bill_key)
-- Inputs:  fact_bill_event, dim_bill, dim_session
-- Leakage: LABEL TABLE. Built from a bill's whole history, so it is hindsight by design.
--          Never join it into features; the training spine may use resolution_date only to
--          decide which (bill, day) rows are still open.
--
-- How a bill ended (D-01, D-27, D-31):
--   terminal_class  enacted | failed | incorporated | continued | open (live, not yet settled)
--   enacted         1 if the bill number received a chapter; incorporated counts as 0
--   policy_enacted  enacted, or incorporated into a bill that was enacted

-- [1] What: the in-scope bills' events with the session calendar alongside.
--     | Why: every later step compares events with deadlines. | Edge cases: carryovers are
--       kept (invariant 3) and resolve from their odd-year record.
WITH ev AS (
    SELECT e.bill_key, e.session_code, e.bill_number, e.event_seq, e.event_date, e.chamber,
           e.event_type, e.milestone, e.terminal_class, e.chapter_number,
           e.incorporated_into_number, e.raw_text, b.chamber_of_origin
    FROM {{ ref('fact_bill_event') }} AS e
    JOIN {{ ref('dim_bill') }} AS b USING (bill_key)
    WHERE b.is_in_scope
),

-- [2] What: the last event that reopened the bill.
--     | Why: D-27: terminal-looking actions are sometimes undone (2026 HB496: continued Feb 6,
--       reconsidered Feb 13, then Chapter 623). A reconsideration, a removal from the table, or
--       any later milestone M1-M3 means the bill was alive after an earlier "terminal" event.
--       | Edge cases: M4 rows are terminal themselves, so they do not count as reopening.
reopen AS (
    SELECT bill_key, max(event_seq) AS last_reopen_seq
    FROM ev
    WHERE event_type IN ('reconsidered', 'removed_from_table')
       OR milestone IN ('M1', 'M2', 'M3')
    GROUP BY bill_key
),

-- [3] What: terminal events after the last reopening; the last one decides the class and
--     the start of the final run of that class decides the date.
--     | Why: D-27: the outcome is the LAST terminal event. An odd-year carryover record repeats
--       the even-year "Continued to 2027 in X" and then adds "Left in X" at the fall deadline:
--       the bill failed. But the date is the start of the final same-class run, because a bill
--       passed by indefinitely on Feb 1 and "Left in" at crossover died on Feb 1.
--       | Edge cases: n_terminal_classes > 1 flags a run that mixes classes for review.
valid_terminal AS (
    SELECT ev.*,
           last_value(ev.terminal_class) OVER (
               PARTITION BY ev.bill_key ORDER BY ev.event_date, ev.event_seq
               ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)          AS final_class,
           count(DISTINCT ev.terminal_class) OVER (PARTITION BY ev.bill_key)      AS n_terminal_classes
    FROM ev
    LEFT JOIN reopen AS r USING (bill_key)
    WHERE ev.terminal_class IS NOT NULL
      AND ev.event_seq > coalesce(r.last_reopen_seq, 0)
),
-- [3b] What: where the bill's final run of same-class terminal events begins. | Why: the
--     outcome is dated by the first event of that run (passed by indefinitely on Feb 1, then
--     "Left in" at crossover: died Feb 1). | Edge cases: 0 when every terminal event has the
--     final class.
run_start AS (
    SELECT bill_key,
           coalesce(max(event_seq) FILTER (WHERE terminal_class <> final_class), 0) AS before_run_seq
    FROM valid_terminal
    GROUP BY bill_key
),
-- [3c] What: the terminal events of the final run, with the deciding event's type. | Why: the
--     label is the last terminal event (D-27); its date is the run's first. | Edge cases: a
--     reopened bill's earlier terminal events were already dropped in valid_terminal.
decided AS (
    SELECT v.*,
           last_value(v.event_type) OVER (
               PARTITION BY v.bill_key ORDER BY v.event_date, v.event_seq
               ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)          AS final_event_type
    FROM valid_terminal AS v
    JOIN run_start AS rs USING (bill_key)
    WHERE v.event_seq > rs.before_run_seq
    QUALIFY row_number() OVER (PARTITION BY v.bill_key ORDER BY v.event_date, v.event_seq
                               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
),

-- [4] What: terminal events that were later undone.
--     | Why: tests check the reversed-terminal fixtures (HB496, HB994, SB328, SB729).
--       | Edge cases: counts every terminal before the last reopening.
reversed AS (
    SELECT ev.bill_key, count(*) AS n_reversed_terminals
    FROM ev JOIN reopen AS r USING (bill_key)
    WHERE ev.terminal_class IS NOT NULL AND ev.event_seq < r.last_reopen_seq
    GROUP BY ev.bill_key
),

-- [5] What: one summary row of progress and governor facts per bill.
--     | Why: death_stage, implicit deaths and the veto columns need them. | Edge cases:
--       passage is counted per chamber using the action's chamber marker.
progress AS (
    SELECT
        bill_key,
        any_value(session_code)                                                   AS session_code,
        any_value(chamber_of_origin)                                              AS chamber_of_origin,
        max(event_date)                                                           AS last_event_date,
        bool_or(event_type = 'passed_chamber' AND chamber = chamber_of_origin)    AS passed_origin,
        bool_or(event_type = 'passed_chamber' AND chamber <> chamber_of_origin)   AS passed_second,
        bool_or(milestone = 'M3')                                                 AS reached_m3,
        bool_or(event_type = 'vetoed')                                            AS is_vetoed,
        min(event_date) FILTER (WHERE event_type = 'vetoed')                      AS first_veto_date,
        max(event_date) FILTER (WHERE event_type = 'vetoed')                      AS last_veto_date,
        bool_or(event_type = 'veto_overridden')                                   AS has_override_vote,
        bool_or(event_type = 'continued_to_special_session')                      AS went_to_special_session,
        bool_or(event_type IN ('governor_amendments_returned', 'governor_amendments_received',
                               'governor_amendments_adopted', 'enacted_reenrolled'))
                                                                                  AS governor_amended,
        max(chapter_number)                                                       AS chapter_number
    FROM ev
    GROUP BY bill_key
),

-- [6] What: deadlines that can date a death, including the prior session's fall carryover
--     deadline. | Why: D-31.1: "Left in" is dated to the deadline it enforces, not the day
--     the clerk recorded it (2026 crossover actions are dated the day after crossover).
--     | Edge cases: the 2025 record holds 2024's carryover deaths, dated by 2024's deadline.
deadlines AS (
    SELECT s.session_code, d.deadline
    FROM {{ ref('dim_session') }} AS s
    LEFT JOIN {{ ref('dim_session') }} AS p ON p.session_year = s.session_year - 1
    CROSS JOIN LATERAL (VALUES (s.crossover_date), (s.committee_action_deadline),
                               (s.adjournment_date), (s.carryover_action_deadline),
                               (p.carryover_action_deadline)) AS d(deadline)
    WHERE d.deadline IS NOT NULL
),

-- [7] What: incorporated_into from the surviving bill's side.
--     | Why: D-31.4: LegiScan's "Incorporated by <committee>" rows do not name the surviving
--       bill; the survivor's own "Incorporates HB119 (Patron)" row does. | Edge cases: if two
--       bills claim the same absorbed bill, the earliest claim wins.
incorporates AS (
    SELECT session_code,
           replace(regexp_extract(raw_text, '^Incorporates\s+((?:HB|SB)\s*[0-9]+)', 1), ' ', '')
                                                                   AS absorbed_number,
           bill_number                                             AS surviving_number
    FROM {{ ref('fact_bill_event') }}
    WHERE event_type = 'incorporates_other'
    QUALIFY row_number() OVER (PARTITION BY session_code, absorbed_number
                               ORDER BY event_date, bill_number, event_seq
                               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
),
-- [6b] What: bills a subcommittee incorporated, with the surviving bill from the parentheses.
--     | Why: legacy and LegiScan name the survivor only there (D-31). | Edge cases: a missing
--       number leaves into_number NULL.
subcommittee_incorporate AS (
    SELECT bill_key,
           replace(regexp_extract(raw_text, '\(((?:HB|SB)\s*[0-9]+)', 1), ' ', '') AS into_number
    FROM ev
    WHERE event_type = 'subcommittee_incorporate'
      AND regexp_matches(raw_text, '\((?:HB|SB)\s*[0-9]+')
    QUALIFY row_number() OVER (PARTITION BY bill_key ORDER BY event_date DESC, event_seq DESC
                               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
),

-- [8] What: the outcome before policy_enacted, with implicit deaths filled in.
--     | Why: death is often implicit: a deadline passes with no action (invariant 2). A bill
--       not passed by its own chamber dies at crossover; one passed there but not by both dies
--       at adjournment, or, once both chambers passed it, at the governor's action deadline
--       if it was never enrolled (D-57); a vetoed bill not overridden dies when the reconvened
--       session ends.
--       If the bill moved after that deadline, or was continued to a special session (2021,
--       2022), the death is dated to the session's last chamber action (D-37). A veto issued on
--       or after the reconvened session ends the bill on the veto date. | Edge cases: when the
--       chosen deadline is later than the data, the live bill is 'open'.
outcome AS (
    SELECT
        b.bill_key, b.session_code, b.bill_number, b.is_carryover,
        p.last_event_date, p.passed_origin, p.passed_second, p.reached_m3, p.is_vetoed,
        p.first_veto_date, p.last_veto_date, p.has_override_vote, p.governor_amended,
        p.went_to_special_session,
        p.chapter_number, s.reconvened_date, s.data_through_date, s.special_session_adjournment,
        d.final_class                                               AS explicit_class,
        d.event_type                                                AS terminal_event_type,
        d.event_seq                                                 AS terminal_event_seq,
        d.event_date                                                AS terminal_event_date,
        d.n_terminal_classes,
        coalesce(rv.n_reversed_terminals, 0)                        AS n_reversed_terminals,
        coalesce(d.incorporated_into_number, i.surviving_number, si.into_number) AS into_number,
        CASE
            -- the latest deadline on or before the "Left in" that the bill had not already
            -- passed: never before its own earlier actions, and never crossover for a bill
            -- its own chamber passed (crossover does not apply to it). With no such deadline
            -- the death is dated the day it was recorded (2021 HB2313: left in a Senate
            -- committee on 02-23 during Special Session I, which had no committee deadline).
            WHEN d.event_type = 'left_in_committee' THEN
                coalesce(
                    (SELECT max(dl.deadline) FROM deadlines AS dl
                     WHERE dl.session_code = b.session_code
                       AND dl.deadline <= d.event_date
                       AND dl.deadline >= coalesce(
                               (SELECT max(e2.event_date) FROM ev AS e2
                                WHERE e2.bill_key = b.bill_key AND e2.event_seq < d.event_seq),
                               DATE '1900-01-01')
                       AND NOT (coalesce(p.passed_origin, FALSE)
                                AND dl.deadline = s.crossover_date)),
                    d.event_date)
            ELSE d.event_date
        END                                                         AS explicit_date,
        CASE
            WHEN p.is_vetoed AND p.reached_m3 THEN s.reconvened_date
            -- returned with amendments: pending until the reconvened session votes and the
            -- governor acts again (2025 HB2501: recommendation Mar 24, enacted Apr 2)
            WHEN p.reached_m3 AND p.governor_amended
                THEN coalesce(s.reconvened_return_deadline, s.final_outcomes_settled,
                              s.reconvened_date)
            WHEN p.reached_m3 THEN s.governor_action_deadline
            -- passed both chambers but not yet enrolled: LIS records "Enrolled" in batches 6-16
            -- days after adjournment (2016-2025; 2024's 16 is the longest), so adjournment cannot
            -- date this death without knowing the enrollment never came (D-57, option b). The
            -- fixed cut-off is the governor's action deadline: a bill not enrolled by then never
            -- was in 2016-2025 (the 8-26 a session that never are failed in conference). Read
            -- as of d, the bill stays open until then, as it does in the full build.
            WHEN p.passed_origin AND p.passed_second THEN s.governor_action_deadline
            WHEN p.passed_origin THEN s.adjournment_date
            ELSE s.crossover_date
        END                                                         AS stage_deadline,
        s.adjournment_date,
        s.last_chamber_action_date,
        s.final_outcomes_settled,
        b.session_code = (SELECT max(session_code) FROM {{ ref('dim_session') }}) AS is_live_session
    FROM {{ ref('dim_bill') }} AS b
    JOIN {{ ref('dim_session') }} AS s USING (session_code)
    LEFT JOIN progress AS p USING (bill_key)
    LEFT JOIN decided AS d USING (bill_key)
    LEFT JOIN reversed AS rv USING (bill_key)
    LEFT JOIN incorporates AS i
           ON i.session_code = b.session_code AND i.absorbed_number = b.bill_number
    LEFT JOIN subcommittee_incorporate AS si USING (bill_key)
    WHERE b.is_in_scope
),
-- [8] What: the terminal class and resolution date, explicit or implied by a deadline.
--     | Why: death is often implicit (invariant 2): no action by crossover or adjournment.
--       | Edge cases: see the CASE branches; the live session can stay 'open' ([8b]).
resolved AS (
    SELECT
        *,
        CASE
            WHEN explicit_class IS NOT NULL THEN explicit_date
            -- a veto issued on or after the reconvened session cannot be overridden: it ends
            -- the bill that day (2025 HB1716: amendments returned, then vetoed on May 2)
            WHEN is_vetoed AND reached_m3 AND last_veto_date >= reconvened_date THEN last_veto_date
            -- a bill continued to a special session lived until that session adjourned, when
            -- the calendar knows the date (2021 Special Session I, D-43), else until the
            -- session's last chamber action (2022 HB1306 was never taken up again)
            -- (a bill that went on to be enrolled is past this branch's reach: it is dated by
            -- its stage deadline, e.g. a veto stands until the reconvened session, D-37)
            -- A bill that had passed both chambers there is not dead before the enrollment
            -- cut-off (D-57): 2021's enrollments came up to 8 days after Special Session I
            -- ended on Mar 1, and dating their deaths at Mar 1 left training rows that only the
            -- later enrollment justified (leakage audit; greatest skips the NULL otherwise).
            WHEN went_to_special_session AND NOT coalesce(reached_m3, FALSE)
                THEN greatest(last_event_date,
                              coalesce(special_session_adjournment, last_chamber_action_date),
                              CASE WHEN passed_origin AND passed_second THEN stage_deadline END)
            WHEN last_event_date <= stage_deadline THEN stage_deadline
            WHEN last_event_date <= adjournment_date THEN adjournment_date
            ELSE greatest(last_event_date, last_chamber_action_date)
        END                                                         AS implicit_or_explicit_date,
        -- read only by the live open-check [8b], so closed-session labels never depend on it
        explicit_class IS NULL
            AND NOT (is_vetoed AND reached_m3 AND last_veto_date >= reconvened_date)
            AND (
                -- continued to a special session whose end the calendar does not know (2022):
                -- live, nobody knows when it will end, so the bill stays open until outcomes
                -- settle. Found by the as-of replay of 2022-03-25 (D-48): the replay had
                -- dated these 45 bills' deaths to the regular session's last action.
                (went_to_special_session AND NOT coalesce(reached_m3, FALSE)
                 AND special_session_adjournment IS NULL)
                OR (last_event_date > coalesce(stage_deadline, DATE '1900-01-01')
                    AND last_event_date > coalesce(adjournment_date, DATE '1900-01-01')))
                                                                    AS uses_fallback_date
    FROM outcome
),
-- [8b] What: is the bill still open in the live session?
--     | Why: a live bill is not dead until its deadline is behind the data. The deadline day
--       itself is still live (the floor votes on crossover day), so the data must run past it;
--       and a fallback date (no deadline applies) is never final before outcomes settle.
--       | Edge cases: closed sessions are never open; data_through_date, not the wall clock,
--       keeps rebuilds repeatable.
open_check AS (
    SELECT
        *,
        coalesce(is_live_session AND explicit_class IS NULL
            AND (implicit_or_explicit_date >= data_through_date
                 OR (uses_fallback_date AND data_through_date
                         <= coalesce(final_outcomes_settled, DATE '9999-12-31'))), FALSE)
                                                                    AS is_open
    FROM resolved
)

-- [9] What: final columns, policy_enacted via the surviving bill, and the veto round.
--     | Why: policy_enacted is the secondary target (D-01). | Edge cases: a chain of
--       incorporations is followed one step; an incorporated bill's policy_enacted stays NULL
--       while its survivor is open, since the survivor may yet be enacted (owner, D-01, D-53);
--       it counts incorporation only, not identical bills; veto_round is 1 before the
--       reconvened session and 2 on or after it (D-31.5).
SELECT
    r.bill_key,
    r.session_code,
    r.bill_number,
    r.is_carryover,
    CASE
        WHEN r.explicit_class IS NOT NULL THEN r.explicit_class
        WHEN r.is_open THEN 'open'
        ELSE 'failed'
    END                                                             AS terminal_class,
    CASE
        WHEN r.is_open
        THEN NULL ELSE r.implicit_or_explicit_date
    END                                                             AS resolution_date,
    CASE
        WHEN r.explicit_class IS NOT NULL THEN r.terminal_event_type
        WHEN r.is_open THEN NULL
        WHEN r.is_vetoed AND r.reached_m3 THEN 'veto_not_overridden'
        ELSE 'deadline_passed'
    END                                                             AS resolution_reason,
    CASE
        WHEN coalesce(r.explicit_class, 'failed') NOT IN ('failed', 'continued', 'incorporated')
          OR (r.is_open)
        THEN NULL
        WHEN r.reached_m3 THEN 'governor'
        WHEN r.passed_origin AND r.passed_second THEN 'conference'
        WHEN r.passed_origin THEN 'second_chamber'
        ELSE 'origin_chamber'
    END                                                             AS death_stage,
    CASE WHEN NOT r.is_open
         THEN CASE WHEN r.explicit_class = 'enacted' THEN 1 ELSE 0 END END AS enacted,
    -- coalesce: a bill that died at a deadline has no explicit class, and NULL = 'incorporated'
    -- would make the whole test NULL when a subcommittee had named a survivor that is still
    -- open (2024 HB132 as of 2024-03-16), so policy_enacted would be NULL for a failed bill
    CASE WHEN NOT r.is_open
              AND NOT (coalesce(r.explicit_class = 'incorporated', FALSE)
                       AND coalesce(sv.is_open, FALSE))
         THEN CASE WHEN r.explicit_class = 'enacted'
                     OR (r.explicit_class = 'incorporated' AND sv.explicit_class = 'enacted')
                   THEN 1 ELSE 0 END END                            AS policy_enacted,
    CASE WHEN r.explicit_class = 'enacted' THEN r.chapter_number END AS chapter_number,
    CASE WHEN r.explicit_class = 'incorporated' AND r.into_number IS NOT NULL
         THEN r.session_code || ':' || r.into_number END            AS incorporated_into,
    coalesce(r.is_vetoed, FALSE)                                    AS is_vetoed,
    CASE WHEN r.is_vetoed THEN
         CASE WHEN r.last_veto_date >= r.reconvened_date THEN 2 ELSE 1 END END AS veto_round,
    coalesce(r.is_vetoed AND r.explicit_class = 'enacted', FALSE)   AS veto_overridden,
    coalesce(r.governor_amended, FALSE)                             AS governor_amended,
    CAST(r.terminal_event_seq AS INTEGER)                           AS terminal_event_seq,
    r.n_terminal_classes,
    CAST(r.n_reversed_terminals AS INTEGER)                         AS n_reversed_terminals,
    r.last_event_date
FROM open_check AS r
LEFT JOIN open_check AS sv
       ON sv.session_code = r.session_code AND sv.bill_number = r.into_number
