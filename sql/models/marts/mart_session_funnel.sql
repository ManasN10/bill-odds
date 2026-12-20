-- Model:   mart_session_funnel
-- Grain:   one row per (session_code, chamber_of_origin, patron_party)
-- Keys:    unique (session_code, chamber_of_origin, patron_party)
-- Inputs:  dim_bill, label_bill_outcome, label_stage_timeline, dim_member, dim_session
-- Leakage: diagnostic only (D-45): whole-session outcomes. The public scorecard reads it as its
--          base-rate reference; no feature reads it.
--
-- Population. In-scope HB/SB filed in the session, without carryovers (D-24). The party is the
-- filing chief patron's party in that session (D-25). The live session is included, with
-- is_live_session so its partial counts are never mistaken for final ones.
--
-- Metrics (numerator / denominator):
--   n_bills                 bills filed.
--   n_m1 .. n_m4, rate_m*   bills that reached M1 (cleared the first committee in the origin
--                           chamber), M2 (passed the origin chamber), M3 (passed both chambers,
--                           enrolled) and M4 (enacted, with a chapter) / n_bills.
--   n_open                  live bills not yet resolved (terminal_class 'open').

-- [1] What: one row per bill with its milestones and patron party.
--     | Why: the funnel counts bills, and a bill reaches each milestone at most once.
--     | Edge cases: M4 comes from label enacted, the same definition label_stage_timeline uses.
WITH bills AS (
    SELECT b.session_code, b.chamber_of_origin, m.party AS patron_party, b.bill_key,
        max(CASE WHEN t.milestone = 'M1' THEN 1 ELSE 0 END)                    AS m1,
        max(CASE WHEN t.milestone = 'M2' THEN 1 ELSE 0 END)                    AS m2,
        max(CASE WHEN t.milestone = 'M3' THEN 1 ELSE 0 END)                    AS m3,
        max(o.enacted)                                                         AS m4,
        max(CASE WHEN o.terminal_class = 'open' THEN 1 ELSE 0 END)             AS is_open
    FROM {{ ref('dim_bill') }} AS b
    JOIN {{ ref('label_bill_outcome') }} AS o ON o.bill_key = b.bill_key
    LEFT JOIN {{ ref('label_stage_timeline') }} AS t ON t.bill_key = b.bill_key
    LEFT JOIN {{ ref('dim_member') }} AS m
      ON m.session_code = b.session_code AND m.person_key = b.chief_patron_id
    WHERE b.is_in_scope AND NOT b.is_carryover
    GROUP BY b.session_code, b.chamber_of_origin, m.party, b.bill_key
)

SELECT
    b.session_code,
    s.session_year,
    b.chamber_of_origin,
    b.patron_party,
    b.session_code = (SELECT max(session_code) FROM {{ ref('dim_session') }}) AS is_live_session,
    count(*)                                                                   AS n_bills,
    CAST(sum(b.m1) AS BIGINT)                                                  AS n_m1,
    CAST(sum(b.m2) AS BIGINT)                                                  AS n_m2,
    CAST(sum(b.m3) AS BIGINT)                                                  AS n_m3,
    CAST(sum(b.m4) AS BIGINT)                                                  AS n_m4,
    CAST(sum(b.is_open) AS BIGINT)                                             AS n_open,
    sum(b.m1) / count(*)                                                       AS rate_m1,
    sum(b.m2) / count(*)                                                       AS rate_m2,
    sum(b.m3) / count(*)                                                       AS rate_m3,
    sum(b.m4) / count(*)                                                       AS rate_m4
FROM bills AS b
JOIN {{ ref('dim_session') }} AS s USING (session_code)
GROUP BY b.session_code, s.session_year, b.chamber_of_origin, b.patron_party
