{{ config(tags=['needs_data']) }}
-- Assertions for dim_member and dim_member_crosswalk. Each block returns violating rows.

-- [1] Unique (session_code, person_key).
SELECT 'duplicate_key' AS check_name, session_code || ':' || person_key AS detail
FROM {{ ref('dim_member') }}
GROUP BY session_code, person_key HAVING count(*) > 1

UNION ALL
-- [2] Party and chamber are known for every member, and party is D, R or I.
SELECT 'bad_party_or_chamber', session_code || ':' || person_key || ':' || coalesce(party, 'null')
FROM {{ ref('dim_member') }}
WHERE party IS NULL OR party NOT IN ('D', 'R', 'I') OR chamber NOT IN ('H', 'S')

UNION ALL
-- [3] Every LIS member is resolved: matched to a LegiScan person or reviewed in the seed (D-25).
SELECT 'unmatched_lis_member', member_id || ' ' || member_name
FROM {{ ref('dim_member_crosswalk') }}
WHERE match_method = 'unmatched'

UNION ALL
-- [4] Many-to-one: two LIS ids for one person must be in different chambers (a chamber move),
--     never the same chamber, which would mean a wrong name match.
SELECT 'many_to_one_same_chamber', CAST(people_id AS VARCHAR) || ' ' || string_agg(member_id, ',')
FROM {{ ref('dim_member_crosswalk') }}
WHERE people_id IS NOT NULL
GROUP BY people_id, chamber HAVING count(*) > 1

UNION ALL
-- [5] Every LIS member in a session maps to a dim_member row of that session, so LIS patrons
--     and roll-call votes can find their party.
SELECT 'lis_member_without_dim_member', l.session_code || ':' || l.member_id
FROM {{ ref('stg_lis_members') }} AS l
JOIN {{ ref('dim_member_crosswalk') }} AS x USING (member_id)
LEFT JOIN {{ ref('dim_member') }} AS d
  ON d.session_code = l.session_code
 AND d.person_key = coalesce(CAST(x.people_id AS VARCHAR), 'lis:' || x.member_id)
WHERE d.person_key IS NULL AND l.listed_in = 'members'

UNION ALL
-- [6] Every regular session 2016-2027 has a plausible number of members per chamber: at least
--     the seats (100 House, 40 Senate) less 2 for a vacancy, and at most 6 more for members
--     who left mid-session plus their replacements (2017 Senate: 44). Counted by person, not
--     district: LegiScan's 2024-2025 districts are the pre-redistricting numbers, so districts
--     repeat. The majority-party check is in member_majority_party.sql.
SELECT 'member_count_out_of_range', s.session_code || ' ' || c.chamber || ': ' || CAST(coalesce(n, 0) AS VARCHAR)
FROM {{ ref('dim_session') }} AS s
CROSS JOIN (VALUES ('H'), ('S')) AS c(chamber)
LEFT JOIN (SELECT session_code, chamber, count(*) AS n FROM {{ ref('dim_member') }} GROUP BY ALL) AS k
  ON k.session_code = s.session_code AND k.chamber = c.chamber
WHERE s.session_kind = 'regular'
  AND (coalesce(n, 0) < CASE c.chamber WHEN 'H' THEN 98 ELSE 38 END
       OR n > CASE c.chamber WHEN 'H' THEN 106 ELSE 46 END)

UNION ALL
-- [7] Every override row is used: by a dim_member row, or by LIS roll-call votes (the
--     Speaker's H0000), and has a source (D-25 as amended in D-43).
SELECT 'override_unused_or_unsourced', o.session_code || ':' || o.person_key
FROM {{ ref('member_party_overrides') }} AS o
WHERE coalesce(trim(o.source), '') = ''
   OR (NOT EXISTS (SELECT 1 FROM {{ ref('dim_member') }} AS d
                   WHERE d.session_code = o.session_code AND d.person_key = o.person_key)
       AND NOT EXISTS (SELECT 1 FROM {{ ref('stg_roll_call_votes') }} AS v
                       WHERE v.roll_source = 'lis' AND v.roll_session_code = o.session_code
                         AND 'lis:' || v.member_key = o.person_key))

UNION ALL
-- [8] A row whose party comes from a prior session is flagged as carried forward.
SELECT 'carried_flag_mismatch', session_code || ':' || person_key
FROM {{ ref('dim_member') }}
WHERE (party_source = 'legiscan_prior_session') AND NOT is_carried_forward
