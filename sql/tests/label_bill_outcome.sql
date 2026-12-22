-- Assertions for label_bill_outcome (invariant 2, D-01, D-27, D-31).
-- Every row returned is a violation.
SELECT 'duplicate bill_key' AS problem, bill_key AS detail
FROM {{ ref('label_bill_outcome') }} GROUP BY bill_key HAVING count(*) > 1
UNION ALL
-- [1] exactly one outcome for every in-scope bill
SELECT 'in-scope bill without outcome', b.bill_key
FROM {{ ref('dim_bill') }} AS b
LEFT JOIN {{ ref('label_bill_outcome') }} AS o USING (bill_key)
WHERE b.is_in_scope AND o.bill_key IS NULL
UNION ALL
-- [2] accepted values
SELECT 'bad terminal_class', bill_key FROM {{ ref('label_bill_outcome') }}
WHERE terminal_class NOT IN ('enacted', 'failed', 'incorporated', 'continued', 'open')
UNION ALL
-- [3] 'open' only in a session whose data has not passed its deadlines, never in training
SELECT 'open bill in a closed session', bill_key FROM {{ ref('label_bill_outcome') }}
WHERE terminal_class = 'open'
  AND session_code <> (SELECT max(session_code) FROM {{ ref('dim_session') }})
UNION ALL
-- [4] enacted <=> a chapter number; incorporated counts as 0 (D-01)
SELECT 'enacted without chapter', bill_key FROM {{ ref('label_bill_outcome') }}
WHERE enacted = 1 AND chapter_number IS NULL
UNION ALL
SELECT 'enacted flag disagrees with class', bill_key FROM {{ ref('label_bill_outcome') }}
WHERE (terminal_class = 'enacted') <> (enacted = 1) AND terminal_class <> 'open'
UNION ALL
SELECT 'policy_enacted below enacted', bill_key FROM {{ ref('label_bill_outcome') }}
WHERE policy_enacted < enacted
UNION ALL
-- [4b] policy_enacted is NULL exactly when the bill, or the survivor it was incorporated
--      into, is still open (owner, D-01, D-53)
SELECT 'policy_enacted NULL rule', o.bill_key
FROM {{ ref('label_bill_outcome') }} AS o
LEFT JOIN {{ ref('label_bill_outcome') }} AS sv ON sv.bill_key = o.incorporated_into
WHERE (o.policy_enacted IS NULL)
   <> (o.terminal_class = 'open'
       OR (o.terminal_class = 'incorporated' AND coalesce(sv.terminal_class = 'open', FALSE)))
UNION ALL
-- [5] continued only in even years (odd-year bills cannot be carried over)
SELECT 'continued in an odd year', bill_key FROM {{ ref('label_bill_outcome') }}
WHERE terminal_class = 'continued' AND CAST(left(session_code, 4) AS INTEGER) % 2 = 1
UNION ALL
-- [6] incorporated_into points at a real bill of the same session
SELECT 'incorporated_into not a bill', o.bill_key
FROM {{ ref('label_bill_outcome') }} AS o
LEFT JOIN {{ ref('dim_bill') }} AS b ON b.bill_key = o.incorporated_into
WHERE o.incorporated_into IS NOT NULL AND b.bill_key IS NULL
UNION ALL
-- [7] a closed bill has a resolution date no earlier than its first event
SELECT 'missing or early resolution_date', o.bill_key
FROM {{ ref('label_bill_outcome') }} AS o JOIN {{ ref('dim_bill') }} AS b USING (bill_key)
WHERE o.terminal_class <> 'open'
  AND (o.resolution_date IS NULL OR o.resolution_date < b.first_event_date)
UNION ALL
-- [8] D-24: no odd-year carryover may survive (if this fires, stop and revisit D-24)
SELECT 'odd-year carryover survived', bill_key FROM {{ ref('label_bill_outcome') }}
WHERE is_carryover AND terminal_class NOT IN ('failed', 'incorporated', 'open')
UNION ALL
-- [9] veto bookkeeping
SELECT 'veto_round without veto', bill_key FROM {{ ref('label_bill_outcome') }}
WHERE veto_round IS NOT NULL AND NOT is_vetoed
UNION ALL
-- [10] an explicit outcome is never dated before the bill's own earlier actions: the date
--      decides which training rows are open, so too early a date would drop real days
SELECT 'resolution_date before an earlier action', o.bill_key
FROM {{ ref('label_bill_outcome') }} AS o
JOIN {{ ref('fact_bill_event') }} AS e
  ON e.bill_key = o.bill_key AND e.event_seq < o.terminal_event_seq
WHERE o.terminal_event_seq IS NOT NULL
GROUP BY o.bill_key, o.resolution_date
HAVING o.resolution_date < max(e.event_date)
UNION ALL
-- [11] mixed terminal classes after the last reopening are listed for review; the four known
--      cases (2020 HB11, HB1338; 2026 HB1238, SB393) are a failure, then a continuance.
--      Odd-year carryover records always mix "Continued" (repeated from the even year) with
--      the fall "Left in", so they are left out.
SELECT 'unreviewed mixed terminal classes', bill_key FROM {{ ref('label_bill_outcome') }}
WHERE n_terminal_classes > 1 AND NOT is_carryover
  AND bill_key NOT IN ('20201:HB11', '20201:HB1338', '20261:HB1238', '20261:SB393')

UNION ALL
-- A vetoed bill that failed stands until the reconvened session can override it (D-37), and a
-- bill its own chamber passed is never dated to crossover by a "Left in" (D-43 audit).
SELECT 'veto_resolved_before_reconvened', l.bill_key
FROM {{ ref('label_bill_outcome') }} AS l
JOIN {{ ref('dim_session') }} AS s USING (session_code)
WHERE l.resolution_reason = 'veto_not_overridden' AND l.resolution_date < s.reconvened_date


UNION ALL
SELECT 'second_chamber_left_in_dated_to_crossover', l.bill_key
FROM {{ ref('label_bill_outcome') }} AS l
JOIN {{ ref('dim_session') }} AS s USING (session_code)
WHERE l.resolution_reason = 'left_in_committee'
  AND l.death_stage IN ('second_chamber', 'conference', 'governor')
  AND l.resolution_date = s.crossover_date

UNION ALL
-- [D-44] Each reviewed history correction yields exactly the outcome, chapter and date its
--     seed row records (the seed is checked against the pipeline, not trusted blindly).
SELECT 'correction_label_mismatch', c.session_code || ':' || c.bill_number
FROM {{ ref('history_corrections') }} AS c
LEFT JOIN {{ ref('label_bill_outcome') }} AS l
  ON l.bill_key = c.session_code || ':' || c.bill_number
WHERE l.terminal_class IS DISTINCT FROM c.outcome
   OR l.chapter_number IS DISTINCT FROM c.chapter_number
   OR l.resolution_date IS DISTINCT FROM c.event_date

UNION ALL
-- [D-44] A correction is dropped once a source carries the governor's final action itself,
--     in any wording or on any date (else the bill would hold two approvals).
SELECT 'correction_no_longer_needed', c.session_code || ':' || c.bill_number
FROM {{ ref('history_corrections') }} AS c
JOIN {{ ref('fact_bill_event') }} AS e
  ON e.bill_key = c.session_code || ':' || c.bill_number
 AND e.source <> 'correction'
 AND (e.event_type IN ('governor_approved', 'enacted_reenrolled', 'vetoed', 'veto_received')
      OR e.chapter_number IS NOT NULL)

UNION ALL
-- [D-44] In a closed session, an in-scope bill that was enrolled has some governor action or
--     a chapter: an enrolled bill is signed, vetoed, amended or becomes law. A failure means a
--     source dropped the governor's action (LegiScan 2021: eight bills, now corrected).
SELECT 'enrolled_without_governor_action', b.bill_key
FROM {{ ref('dim_bill') }} AS b
JOIN {{ ref('fact_bill_event') }} AS e USING (bill_key)
WHERE b.is_in_scope
  AND b.session_code < (SELECT max(session_code) FROM {{ ref('dim_session') }})
GROUP BY b.bill_key
-- (a "G" row alone is not an action: the Governor's Action Deadline notice is one)
HAVING bool_or(e.event_type = 'enrolled')
   AND NOT bool_or(e.chapter_number IS NOT NULL
                   OR e.event_type IN ('governor_approved', 'chapter_text', 'enacted_reenrolled',
                                       'vetoed', 'veto_received', 'veto_sustained',
                                       'veto_overridden', 'governor_amendments_received',
                                       'governor_amendments_returned',
                                       'governor_amendments_adopted', 'governor_request'))
