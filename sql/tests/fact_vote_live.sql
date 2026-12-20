{{ config(severity='warn') }}
-- Live-session vote checks: warn, never block the build (D-32). The CI job opens an issue on a
-- warning. Alert threshold (D-41): a join rate under 90% once the session has 50 votes, or any
-- vote id in an unknown format.
SELECT 'live_unknown_vote_id_format' AS check_name, vote_id AS detail
FROM {{ ref('fact_vote') }}
WHERE vote_id_format = 'unknown'
  AND session_code = (SELECT max(session_code) FROM {{ ref('dim_session') }})

UNION ALL
SELECT 'live_low_join_rate', session_code || ': ' || CAST(round(avg(has_roll_call::INT), 4) AS VARCHAR)
FROM {{ ref('fact_vote') }}
WHERE session_code = (SELECT max(session_code) FROM {{ ref('dim_session') }})
GROUP BY session_code
HAVING count(*) >= 50 AND avg(has_roll_call::INT) < 0.90

UNION ALL
-- A live member vote with no party (a special-election winner LegiScan does not list yet, or
-- an H0000 key with no override row for the session): add the person or a sourced override.
SELECT 'live_member_without_party', v.roll_session_code || ' ' || v.member_key
FROM {{ ref('stg_roll_call_votes') }} AS v
LEFT JOIN {{ ref('dim_member_crosswalk') }} AS x
  ON v.roll_source = 'lis' AND x.member_id = v.member_key
LEFT JOIN {{ ref('dim_member') }} AS m
  ON m.session_code = v.roll_session_code
 AND m.person_key = CASE WHEN v.roll_source = 'lis'
                         THEN coalesce(CAST(x.people_id AS VARCHAR), 'lis:' || x.member_id)
                         ELSE v.member_key END
LEFT JOIN {{ ref('member_party_overrides') }} AS o
  ON v.roll_source = 'lis' AND x.member_id IS NULL
 AND o.session_code = v.roll_session_code AND o.person_key = 'lis:' || v.member_key
WHERE m.person_key IS NULL AND o.party IS NULL
  AND v.roll_session_code = (SELECT max(session_code) FROM {{ ref('dim_session') }})
GROUP BY ALL

