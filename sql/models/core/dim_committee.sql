-- Model:   dim_committee
-- Grain:   one row per (session_code, committee_family_key): a standing committee in a session
-- Keys:    unique (session_code, committee_family_key)
-- Inputs:  fact_bill_event, dim_committee_crosswalk
-- Leakage: n_bills_referred counts the whole session; it is descriptive, never a feature
--          (features count referrals as of the snapshot date).
--
-- One row for each committee that acted on at least one bill in the session, under the
-- session's own name for it, with the stable family key and the money-committee flag (D-40).

-- [1] What: committee mentions per session, resolved to a family. | Why: a committee exists in
--     a session if bills were referred to it or it acted on them. | Edge cases: names not in
--     the seed are left out here and listed by the test on fact_bill_event.
WITH mentions AS (
    SELECT e.session_code, e.bill_key, x.chamber, x.committee_name, x.committee_family,
           x.committee_family_key, x.is_money_committee, x.lis_committee_id,
           x.legiscan_committee_id, e.event_type
    FROM {{ ref('fact_bill_event') }} AS e
    JOIN {{ ref('dim_committee_crosswalk') }} AS x USING (committee_family_key, committee_name)
),

-- [2] What: the session's own name for the committee: the one most used that session.
--     | Why: renames happen between sessions, but both names can appear in one session's text
--       (a carried-over bill's old actions). | Edge cases: ties go to the alphabetically first.
names AS (
    SELECT session_code, committee_family_key, committee_name, count(*) AS n
    FROM mentions
    GROUP BY ALL
),
-- [2b] What: the most used name per session and family. | Why: one display name per
--     session. | Edge cases: ties go to the alphabetically first name.
top_name AS (
    SELECT session_code, committee_family_key, committee_name
    FROM names
    QUALIFY row_number() OVER (PARTITION BY session_code, committee_family_key
                               ORDER BY n DESC, committee_name
                               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
)

SELECT
    m.session_code,
    m.committee_family_key,
    any_value(m.chamber)                                           AS chamber,
    any_value(m.committee_family)                                  AS committee_family,
    any_value(t.committee_name)                                    AS committee_name,
    bool_or(m.is_money_committee)                                  AS is_money_committee,
    -- the LIS id only for sessions whose LIS committee list has it (LIS files start in 2023)
    max(x.lis_committee_id) FILTER (WHERE m.session_code BETWEEN x.lis_first_session
                                                             AND x.lis_last_session)
                                                                   AS lis_committee_id,
    max(x.legiscan_committee_id)                                   AS legiscan_committee_id,
    count(DISTINCT m.bill_key) FILTER (WHERE m.event_type IN ('referred', 'rereferred'))
                                                                   AS n_bills_referred
FROM mentions AS m
JOIN top_name AS t USING (session_code, committee_family_key)
LEFT JOIN {{ ref('dim_committee_crosswalk') }} AS x
  ON x.chamber = m.chamber AND x.committee_name = t.committee_name
GROUP BY m.session_code, m.committee_family_key
