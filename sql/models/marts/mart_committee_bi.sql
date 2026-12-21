-- Model:   mart_committee_bi
-- Grain:   one row per (session_code, committee_family_key), every session including the live one
-- Keys:    unique (session_code, committee_family_key)
-- Inputs:  fact_committee_stay, label_committee_fate, label_bill_outcome, dim_bill, dim_session,
--          dim_committee_crosswalk
-- Leakage: diagnostic only (D-45). It reads whole-session outcomes, so no feature may read this
--          mart; the committee priors in feat_bill_day recompute what they need from earlier
--          sessions only.
--
-- Population. In-scope HB/SB of the session, without carryovers (a carryover's committee work
-- belongs to the session it was filed in, so counting it again would double it, D-24).
-- A bill counts once per committee even if it entered that committee twice.
--
-- Metrics (numerator / denominator; exclusions):
--   n_bills_referred          bills with at least one stay in the committee.
--   kill_rate                 n_killed / n_bills_referred. Killed, no-vote death and
--                             subcommittee kill are defined in label_committee_fate: the bill
--                             died in this committee at its last stay, judged by its final
--                             outcome. Withdrawn and incorporated bills are counted separately.
--   no_vote_death_rate        n_no_vote_deaths / n_bills_referred: killed with no recorded
--                             vote (no tally) in the committee or its subcommittees during
--                             the last stay, the "pocket veto". A voice vote is not recorded.
--                             no_vote_share_of_kills uses n_killed as the denominator.
--   subcommittee_kill_share   n_killed_in_subcommittee / n_killed: kills whose last stay had a
--                             subcommittee recommendation to table, pass by indefinitely,
--                             strike, continue, incorporate or not report.
--   median_days_to_first_action  median over stays of days from referral (or day 1, if referred
--                             before the session) to the first (sub)committee recommendation or
--                             decision. Stays never acted on are left out (see n_stays_no_action).
--   friction_rate             n_reported_amended / n_reported: reports "with amendment(s)" or
--                             "with substitute"; substitute_rate counts substitutes only.
--   party_line_vote_share     committee and subcommittee votes with is_party_line true /
--                             votes whose party split is known (roll call matched, D-41).
--   is_money_committee        House Appropriations, House Finance, Senate Finance and
--                             Appropriations (D-40, D-43); kill_rate on those rows is the
--                             money-committee death rate.
--   Live session only: n_open_now (stays still open on dim_session.data_through_date, before
--   their deadline), next_deadline and days_to_next_deadline (scheduled dates, D-43).
--
-- Notes. In 2016-2017 most House subcommittee kills were voice votes ("Subcommittee recommends
-- laying on the table by voice vote"), so no_vote_share_of_kills is 0.61-0.67 there and
-- 0.17-0.42 from 2018, when recorded subcommittee votes become the norm in the data. That is a
-- change in practice, not in the data source. Committees are families (D-40), stable across renames. A floor "Motion to rerefer to
-- committee agreed to" names no committee and opens no stay (246 rows in 2016-2027).

-- [1] What: the session-level facts each row needs. | Why: one place to say which session is
--     live: the latest one in config, as fact_vote_live.sql does. | Edge cases: none.
WITH sess AS (
    SELECT session_code, session_year, day_1, data_through_date,
           session_code = (SELECT max(session_code) FROM {{ ref('dim_session') }}) AS is_live_session
    FROM {{ ref('dim_session') }}
),

-- [2] What: stays of in-scope, non-carryover bills, with each bill's outcome.
--     | Why: kills are judged against the bill's final outcome (D-27): a bill passed by
--       indefinitely and then reconsidered and passed is not a kill. | Edge cases: live bills
--       have outcome 'open'.
st AS (
    SELECT s.bill_key, s.session_code, s.stay_no, s.committee_family_key, s.entry_date,
           s.exit_date, s.exit_kind, s.exit_with_substitute, s.stage_deadline,
           s.first_action_date, s.n_votes, s.n_votes_party_known, s.n_party_line_votes,
           s.has_subcommittee_kill_rec, s.is_last_stay, o.terminal_class, o.resolution_date
    FROM {{ ref('fact_committee_stay') }} AS s
    JOIN {{ ref('dim_bill') }} AS b ON b.bill_key = s.bill_key
    JOIN {{ ref('label_bill_outcome') }} AS o ON o.bill_key = s.bill_key
    WHERE b.is_in_scope AND NOT b.is_carryover
),

-- [3] What: each bill's fate in each committee, from label_committee_fate.
--     | Why: the kill definitions live in one model, shared with the committee priors in
--       feat_bill_day. | Edge cases: see label_committee_fate.
bill_committee AS (
    SELECT bill_key, session_code, committee_family_key, is_killed, is_no_vote_death,
           is_killed_in_subcommittee, is_continued, is_incorporated, is_withdrawn, is_reported,
           is_reported_amended, is_reported_substitute
    FROM {{ ref('label_committee_fate') }}
),

-- [4] What: stay-level aggregates: time to first action and party-line votes.
--     | Why: these are properties of each visit, not of the bill. | Edge cases: a referral
--       before day 1 starts the clock on day 1, so prefiling months do not count as delay.
stay_agg AS (
    SELECT st.session_code, st.committee_family_key,
        median(datediff('day', greatest(st.entry_date, s.day_1), st.first_action_date))
            FILTER (WHERE st.first_action_date IS NOT NULL)                    AS median_days_to_first_action,
        count(*) FILTER (WHERE st.first_action_date IS NULL)                   AS n_stays_no_action,
        sum(st.n_votes_party_known)                                            AS n_votes_party_known,
        sum(st.n_party_line_votes)                                             AS n_party_line_votes
    FROM st
    JOIN sess AS s USING (session_code)
    GROUP BY st.session_code, st.committee_family_key
),

-- [5] What: the live backlog: stays still open on the last day the data covers.
--     | Why: the 2027 dashboard shows what is waiting in each committee. | Edge cases: a stay
--       is open until its exit, its scheduled deadline or the bill's resolution, whichever
--       comes first; the deadline day itself is still open (D-37.4).
live_open AS (
    SELECT st.session_code, st.committee_family_key,
           count(DISTINCT st.bill_key)                                         AS n_open_now,
           min(st.stage_deadline)                                              AS next_deadline
    FROM st
    JOIN sess AS s USING (session_code)
    WHERE s.is_live_session
      AND st.entry_date <= s.data_through_date
      AND (st.exit_date IS NULL OR st.exit_date > s.data_through_date)
      AND st.stage_deadline >= s.data_through_date
      AND (st.resolution_date IS NULL OR st.resolution_date > s.data_through_date)
    GROUP BY st.session_code, st.committee_family_key
),

-- [5] What: the per-(session, committee) metrics. | Why: the dashboard table (header defines
--     each one). | Edge cases: rates are NULL when the denominator is 0.
agg AS (
    SELECT session_code, committee_family_key,
        count(*)                                                               AS n_bills_referred,
        count(*) FILTER (WHERE is_killed)                                      AS n_killed,
        count(*) FILTER (WHERE is_no_vote_death)                               AS n_no_vote_deaths,
        count(*) FILTER (WHERE is_killed_in_subcommittee)                      AS n_killed_in_subcommittee,
        count(*) FILTER (WHERE is_continued)                                   AS n_continued,
        count(*) FILTER (WHERE is_incorporated)                                AS n_incorporated,
        count(*) FILTER (WHERE is_withdrawn)                                   AS n_withdrawn,
        count(*) FILTER (WHERE is_reported)                                    AS n_reported,
        count(*) FILTER (WHERE is_reported_amended)                            AS n_reported_amended,
        count(*) FILTER (WHERE is_reported_substitute)                         AS n_reported_substitute
    FROM bill_committee
    GROUP BY session_code, committee_family_key
)

SELECT
    a.session_code,
    s.session_year,
    a.committee_family_key,
    left(a.committee_family_key, 1)                                            AS chamber,
    cw.committee_family,
    cw.is_money_committee,
    s.is_live_session,
    a.n_bills_referred,
    a.n_killed,
    CAST(a.n_killed AS DOUBLE) / a.n_bills_referred                            AS kill_rate,
    a.n_no_vote_deaths,
    CAST(a.n_no_vote_deaths AS DOUBLE) / a.n_bills_referred                    AS no_vote_death_rate,
    CAST(a.n_no_vote_deaths AS DOUBLE) / nullif(a.n_killed, 0)                 AS no_vote_share_of_kills,
    a.n_killed_in_subcommittee,
    CAST(a.n_killed_in_subcommittee AS DOUBLE) / nullif(a.n_killed, 0)         AS subcommittee_kill_share,
    a.n_continued,
    a.n_incorporated,
    a.n_withdrawn,
    a.n_reported,
    a.n_reported_amended,
    a.n_reported_substitute,
    CAST(a.n_reported_amended AS DOUBLE) / nullif(a.n_reported, 0)             AS friction_rate,
    CAST(a.n_reported_substitute AS DOUBLE) / nullif(a.n_reported, 0)          AS substitute_rate,
    CAST(g.median_days_to_first_action AS DOUBLE)                              AS median_days_to_first_action,
    g.n_stays_no_action,
    CAST(g.n_votes_party_known AS BIGINT)                                      AS n_votes_party_known,
    CAST(g.n_party_line_votes AS DOUBLE) / nullif(g.n_votes_party_known, 0)    AS party_line_vote_share,
    CASE WHEN s.is_live_session THEN coalesce(l.n_open_now, 0) END             AS n_open_now,
    l.next_deadline,
    datediff('day', s.data_through_date, l.next_deadline)                      AS days_to_next_deadline
FROM agg AS a
JOIN sess AS s USING (session_code)
LEFT JOIN stay_agg AS g USING (session_code, committee_family_key)
LEFT JOIN live_open AS l USING (session_code, committee_family_key)
LEFT JOIN (SELECT DISTINCT committee_family_key, committee_family, is_money_committee
           FROM {{ ref('dim_committee_crosswalk') }}) AS cw USING (committee_family_key)
