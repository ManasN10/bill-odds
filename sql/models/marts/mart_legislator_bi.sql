-- Model:   mart_legislator_bi
-- Grain:   one row per (session_code, person_key): every member LegiScan lists for the session
--          (dim_member), whether or not they filed a bill
-- Keys:    unique (session_code, person_key)
-- Inputs:  dim_member, dim_bill, label_bill_outcome, label_stage_timeline, fact_patron,
--          fact_committee_stay, dim_session
-- Leakage: diagnostic only (D-45): whole-session outcomes and final co-patron lists. No feature
--          reads it; patron_prior_pass_rate in feat_bill_day recomputes from earlier sessions.
--
-- Population. In-scope HB/SB filed in the session (no carryovers, D-24), credited to the filing
-- chief patron (dim_bill.chief_patron_id, D-42). A member is credited in the chamber dim_member
-- gives for that session.
--
-- Metrics (numerator / denominator; exclusions):
--   n_bills                    bills the member filed as chief patron.
--   rate_m1 .. rate_m4         bills that reached M1 (cleared the first committee), M2 (passed
--                              the origin chamber), M3 (passed both chambers) and M4 (enacted)
--                              / n_bills. NULL when n_bills = 0.
--   chamber_median_rate_m*     the median of rate_m* over members of the same chamber and
--                              session with at least one bill; *_vs_chamber is the difference.
--   party_median_rate_m*       the same median over members of the same chamber, session and
--                              party with at least one bill (owner, 2026-12-23): majority-party
--                              bills usually pass more often, so a member is shown beside their
--                              own party too. n_party_members_with_bills is how many members it
--                              rests on. NULL when the member has no party.
--   bipartisan_copatron_index  bills with at least one co-patron or chief co-patron of the other
--                              party / n_bills. Co-patron lists are the final lists (RECON:
--                              current-only), which is valid for describing a closed session
--                              but never as-of; for the live session it is the list at the
--                              last fetch. Both sources carry them for every session 2016-2027.
--   les_score                  a simplified legislative effectiveness score after Volden and
--                              Wiseman (Legislative Effectiveness in the United States Congress:
--                              The Lawmakers, Cambridge University Press, 2014; thelawmakers.org).
--                              Five stages, each worth the same: filed (BILL), cleared committee
--                              M1 (their AIC), passed the origin chamber M2 (ABC), passed both
--                              chambers M3 (PASS), enacted M4 (LAW). In each stage a member's
--                              share of the chamber's weighted total is taken, the five shares
--                              are summed and scaled by N/K, N being the chamber's members that
--                              session and K the number of stages any bill of the chamber has
--                              reached (5 in a closed session; fewer early in the live one), so
--                              the chamber mean is 1. Weights stand in for VW's
--                              significance tiers: a bill whose first referral is to a money
--                              committee (a fiscal bill from filing) weighs 2, any other bill 1.
--                              VW's commemorative tier does not arise: resolutions are out of
--                              scope (invariant 3). The weight uses only the first referral, so
--                              it does not reward a bill for progressing.
--   Not built: chair and leadership flags. No loaded source names them; dropped from v1 (D-43).

-- [1] What: in-scope bills with their filing chief patron, milestones and fiscal weight.
--     | Why: every metric is a count over these bills. | Edge cases: a bill whose first stay
--       is in a money committee gets weight 2; a bill never referred weighs 1.
WITH bills AS (
    SELECT b.bill_key, b.session_code, b.chief_patron_id AS person_key,
        max(CASE WHEN t.milestone = 'M1' THEN 1 ELSE 0 END)                    AS m1,
        max(CASE WHEN t.milestone = 'M2' THEN 1 ELSE 0 END)                    AS m2,
        max(CASE WHEN t.milestone = 'M3' THEN 1 ELSE 0 END)                    AS m3,
        max(o.enacted)                                                         AS m4,
        CASE WHEN bool_or(fs.is_money_committee) THEN 2 ELSE 1 END             AS weight
    FROM {{ ref('dim_bill') }} AS b
    JOIN {{ ref('label_bill_outcome') }} AS o ON o.bill_key = b.bill_key
    LEFT JOIN {{ ref('label_stage_timeline') }} AS t ON t.bill_key = b.bill_key
    LEFT JOIN {{ ref('fact_committee_stay') }} AS fs
      ON fs.bill_key = b.bill_key AND fs.stay_no = 1
    WHERE b.is_in_scope AND NOT b.is_carryover
    GROUP BY b.bill_key, b.session_code, b.chief_patron_id
),

-- [2] What: bills with at least one co-patron of the other party.
--     | Why: the bipartisan index. | Edge cases: co-patrons with no party never count as
--       the other party; the chief patron's party is the one on the bill (fact_patron).
bipartisan AS (
    SELECT DISTINCT c.bill_key
    FROM {{ ref('fact_patron') }} AS c
    JOIN {{ ref('fact_patron') }} AS p
      ON p.bill_key = c.bill_key AND p.patron_role = 'chief_patron'
    WHERE c.patron_role IN ('co_patron', 'chief_co_patron')
      AND c.party IS NOT NULL AND p.party IS NOT NULL AND c.party <> p.party
),

-- [3] What: per-member counts. | Why: the base for rates and the LES.
--     | Edge cases: members with no bills appear with zeros through the join in [4].
member_counts AS (
    SELECT b.session_code, b.person_key,
        count(*)                                                               AS n_bills,
        sum(b.m1)                                                              AS n_m1,
        sum(b.m2)                                                              AS n_m2,
        sum(b.m3)                                                              AS n_m3,
        sum(b.m4)                                                              AS n_m4,
        count(bp.bill_key)                                                     AS n_bipartisan,
        sum(b.weight)                                                          AS w_bill,
        sum(b.weight * b.m1)                                                   AS w_m1,
        sum(b.weight * b.m2)                                                   AS w_m2,
        sum(b.weight * b.m3)                                                   AS w_m3,
        sum(b.weight * b.m4)                                                   AS w_m4
    FROM bills AS b
    LEFT JOIN bipartisan AS bp ON bp.bill_key = b.bill_key
    GROUP BY b.session_code, b.person_key
),

-- [4] What: every member of the session with their counts (zeros when they filed nothing).
--     | Why: the LES normalizes by the chamber's membership, not only by members who filed.
--     | Edge cases: a chief patron missing from dim_member would drop out; the fact_patron
--       assertions guarantee every chief patron has a member row.
members AS (
    SELECT m.session_code, m.person_key, m.person_name, m.chamber, m.party,
        coalesce(c.n_bills, 0) AS n_bills, coalesce(c.n_m1, 0) AS n_m1,
        coalesce(c.n_m2, 0) AS n_m2, coalesce(c.n_m3, 0) AS n_m3, coalesce(c.n_m4, 0) AS n_m4,
        coalesce(c.n_bipartisan, 0) AS n_bipartisan,
        coalesce(c.w_bill, 0) AS w_bill, coalesce(c.w_m1, 0) AS w_m1,
        coalesce(c.w_m2, 0) AS w_m2, coalesce(c.w_m3, 0) AS w_m3, coalesce(c.w_m4, 0) AS w_m4
    FROM {{ ref('dim_member') }} AS m
    LEFT JOIN member_counts AS c USING (session_code, person_key)
),

-- [5] What: rates, the chamber's totals for the LES, and the chamber medians.
--     | Why: window functions over (session, chamber) give both without a self-join.
--     | Edge cases: medians use members with at least one bill; FILTER keeps zeros out.
rated AS (
    SELECT *,
        CASE WHEN n_bills > 0 THEN CAST(n_m1 AS DOUBLE) / n_bills END            AS rate_m1,
        CASE WHEN n_bills > 0 THEN CAST(n_m2 AS DOUBLE) / n_bills END            AS rate_m2,
        CASE WHEN n_bills > 0 THEN CAST(n_m3 AS DOUBLE) / n_bills END            AS rate_m3,
        CASE WHEN n_bills > 0 THEN CAST(n_m4 AS DOUBLE) / n_bills END            AS rate_m4,
        count(*) OVER ch                                                         AS n_chamber_members,
        sum(w_bill) OVER ch AS t_bill, sum(w_m1) OVER ch AS t_m1, sum(w_m2) OVER ch AS t_m2,
        sum(w_m3) OVER ch AS t_m3, sum(w_m4) OVER ch AS t_m4
    FROM members
    WINDOW ch AS (PARTITION BY session_code, chamber)
),

-- [3b] What: the chamber's median stage rates per session. | Why: each member is shown
--     against the median member. | Edge cases: members with no bills are left out of the medians.
medians AS (
    SELECT session_code, chamber,
        median(rate_m1) AS med_m1, median(rate_m2) AS med_m2,
        median(rate_m3) AS med_m3, median(rate_m4) AS med_m4
    FROM rated
    WHERE n_bills > 0
    GROUP BY session_code, chamber
),

-- [3c] What: the same medians within each party of the chamber.
--     | Why: majority-party bills usually pass more often, so a member's rate is also shown
--       beside the median member of their own party in that chamber. | Edge cases: members with
--       no bills or no party are left out; a party with one member who filed is its own median
--       (n_party_members_with_bills says so).
party_medians AS (
    SELECT session_code, chamber, party,
        median(rate_m1) AS pmed_m1, median(rate_m2) AS pmed_m2,
        median(rate_m3) AS pmed_m3, median(rate_m4) AS pmed_m4,
        count(*)        AS n_party_with_bills
    FROM rated
    WHERE n_bills > 0 AND party IS NOT NULL
    GROUP BY session_code, chamber, party
)

SELECT
    r.session_code,
    r.person_key,
    r.person_name,
    r.chamber,
    r.party,
    CASE r.chamber WHEN 'H' THEN s.house_majority WHEN 'S' THEN s.senate_majority END = r.party
                                                                                 AS is_majority,
    CAST(r.n_bills AS BIGINT)                                                    AS n_bills,
    CAST(r.n_m1 AS BIGINT) AS n_m1, CAST(r.n_m2 AS BIGINT) AS n_m2,
    CAST(r.n_m3 AS BIGINT) AS n_m3, CAST(r.n_m4 AS BIGINT) AS n_m4,
    r.rate_m1, r.rate_m2, r.rate_m3, r.rate_m4,
    CAST(md.med_m1 AS DOUBLE) AS chamber_median_rate_m1,
    CAST(md.med_m2 AS DOUBLE) AS chamber_median_rate_m2,
    CAST(md.med_m3 AS DOUBLE) AS chamber_median_rate_m3,
    CAST(md.med_m4 AS DOUBLE) AS chamber_median_rate_m4,
    r.rate_m1 - md.med_m1 AS rate_m1_vs_chamber,
    r.rate_m2 - md.med_m2 AS rate_m2_vs_chamber,
    r.rate_m3 - md.med_m3 AS rate_m3_vs_chamber,
    r.rate_m4 - md.med_m4 AS rate_m4_vs_chamber,
    CAST(pm.pmed_m1 AS DOUBLE) AS party_median_rate_m1,
    CAST(pm.pmed_m2 AS DOUBLE) AS party_median_rate_m2,
    CAST(pm.pmed_m3 AS DOUBLE) AS party_median_rate_m3,
    CAST(pm.pmed_m4 AS DOUBLE) AS party_median_rate_m4,
    CAST(pm.n_party_with_bills AS BIGINT)                                        AS n_party_members_with_bills,
    CAST(r.n_bipartisan AS BIGINT)                                               AS n_bills_bipartisan,
    CASE WHEN r.n_bills > 0 THEN CAST(r.n_bipartisan AS DOUBLE) / r.n_bills END  AS bipartisan_copatron_index,
    CAST(r.n_chamber_members AS DOUBLE)
      / nullif((r.t_bill > 0)::INTEGER + (r.t_m1 > 0)::INTEGER + (r.t_m2 > 0)::INTEGER
               + (r.t_m3 > 0)::INTEGER + (r.t_m4 > 0)::INTEGER, 0) * (
          coalesce(r.w_bill / nullif(r.t_bill, 0), 0)
        + coalesce(r.w_m1 / nullif(r.t_m1, 0), 0)
        + coalesce(r.w_m2 / nullif(r.t_m2, 0), 0)
        + coalesce(r.w_m3 / nullif(r.t_m3, 0), 0)
        + coalesce(r.w_m4 / nullif(r.t_m4, 0), 0))                               AS les_score
FROM rated AS r
JOIN {{ ref('dim_session') }} AS s USING (session_code)
LEFT JOIN medians AS md USING (session_code, chamber)
LEFT JOIN party_medians AS pm USING (session_code, chamber, party)
