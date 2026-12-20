-- Model:   dim_committee_crosswalk
-- Grain:   one row per (chamber, committee_name): every name a standing committee has had
-- Keys:    unique (chamber, committee_name); unique (lis_committee_id) where not null
-- Inputs:  seed committee_names, bronze.committees (LIS 2023-2027), bronze.legiscan_bills
--          (referrals_json, 2016-2024)
-- Leakage: none (reference data).
--
-- Committees are renamed and renumbered between sessions (House Health, Welfare and
-- Institutions H12 became Health and Human Services H24 in 2024; Senate Courts of Justice was
-- Judiciary S03 from 2020 to 2023). committee_family is the stable name across renames, and
-- committee_family_key ("H:Courts of Justice") is the cross-session key features use (D-40).
-- The name-to-family map is the reviewed seed sql/seeds/committee_names.csv.

-- [1] What: LIS committee ids by name. | Why: new-era History rows carry the id, not the
--     name. | Edge cases: an id keeps one name across 2023-2027 (checked by the test).
WITH lis AS (
    SELECT trim(chamber) AS chamber, trim(com_name) AS committee_name,
           min(trim(com_comno)) AS lis_committee_id,
           min(session_code) AS lis_first_session, max(session_code) AS lis_last_session
    FROM {{ source('bronze', 'committees') }}
    GROUP BY ALL
),

-- [2] What: LegiScan committee ids by name, from the referrals of every bill.
--     | Why: LegiScan is the only committee list for 2016-2022. | Edge cases: subcommittees
--       ("Education: Public Education") are skipped; the House uses subcommittees per
--       committee and they have no stable identity across sessions.
legiscan AS (
    SELECT r.chamber, r.name AS committee_name, min(r.committee_id) AS legiscan_committee_id
    FROM (
        SELECT unnest(from_json(referrals_json,
                      '[{"committee_id":"INTEGER","chamber":"VARCHAR","name":"VARCHAR"}]')) AS r
        FROM {{ source('bronze', 'legiscan_bills') }}
    )
    WHERE NOT contains(r.name, ':')
    GROUP BY ALL
)

SELECT
    s.chamber,
    s.committee_name,
    s.committee_family,
    s.chamber || ':' || s.committee_family                         AS committee_family_key,
    s.is_money_committee,
    l.lis_committee_id,
    l.lis_first_session,
    l.lis_last_session,
    g.legiscan_committee_id,
    s.note
FROM {{ ref('committee_names') }} AS s
LEFT JOIN lis AS l USING (chamber, committee_name)
LEFT JOIN legiscan AS g USING (chamber, committee_name)
