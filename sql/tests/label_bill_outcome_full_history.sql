{{ config(tags=['full_history']) }}
-- Assertions for label_bill_outcome that hold only once the fall deadline for carried-over
-- bills has passed (D-24). An as-of build dated before that deadline (the live build, D-50)
-- correctly shows the even-year carryovers as continued, so the live build excludes the
-- `full_history` tag; the training build runs these as before.
-- [5] continued only in even years (odd-year bills cannot be carried over)
SELECT 'continued in an odd year' AS problem, bill_key AS detail
FROM {{ ref('label_bill_outcome') }}
WHERE terminal_class = 'continued' AND CAST(left(session_code, 4) AS INTEGER) % 2 = 1
UNION ALL
-- [8] D-24: no odd-year carryover may survive (if this fires, stop and revisit D-24)
SELECT 'odd-year carryover survived', bill_key FROM {{ ref('label_bill_outcome') }}
WHERE is_carryover AND terminal_class NOT IN ('failed', 'incorporated', 'open')
