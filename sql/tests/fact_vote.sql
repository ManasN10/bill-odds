-- Assertions for fact_vote. Each block returns violating rows.

-- [1] Unique key, and every vote is an event of fact_bill_event.
SELECT 'duplicate_key' AS check_name, bill_key || ':' || CAST(event_seq AS VARCHAR) AS detail
FROM {{ ref('fact_vote') }}
GROUP BY bill_key, event_seq HAVING count(*) > 1

UNION ALL
SELECT 'vote_without_event', v.bill_key || ':' || CAST(v.event_seq AS VARCHAR)
FROM {{ ref('fact_vote') }} AS v
LEFT JOIN {{ ref('fact_bill_event') }} AS e USING (bill_key, event_seq)
WHERE e.bill_key IS NULL

UNION ALL
-- [2] Vote ids in training sessions have a known format (D-32). The live session warns
--     instead, in fact_vote_live.sql.
SELECT 'unknown_vote_id_format', session_code || ' ' || vote_id
FROM {{ ref('fact_vote') }}
WHERE vote_id_format = 'unknown'
  AND session_code < (SELECT max(session_code) FROM {{ ref('dim_session') }})

UNION ALL
-- [3] Votes without a roll call (D-32): the counts are still there, the party breakdown and
--     is_party_line are null.
SELECT 'no_roll_call_but_party_data', bill_key || ':' || CAST(event_seq AS VARCHAR)
FROM {{ ref('fact_vote') }}
WHERE NOT has_roll_call
  AND (yeas IS NULL OR nays IS NULL OR d_yea IS NOT NULL OR r_yea IS NOT NULL
       OR is_party_line IS NOT NULL OR roll_key IS NOT NULL)

UNION ALL
-- [4] Roll-call join rate per training session is at least 90% (2021, the lowest, is 91.9%).
SELECT 'low_join_rate', session_code || ': ' || CAST(round(avg(has_roll_call::INT), 4) AS VARCHAR)
FROM {{ ref('fact_vote') }}
WHERE session_code < (SELECT max(session_code) FROM {{ ref('dim_session') }})
GROUP BY session_code
HAVING avg(has_roll_call::INT) < 0.90

UNION ALL
-- [5] A matched roll call agrees with the text tally (yeas and nays) on at least 98% of votes
--     per session: otherwise the match rule is pairing the wrong roll calls.
SELECT 'roll_call_disagrees_with_tally', session_code || ': '
       || CAST(round(avg((roll_yea = yeas AND roll_nay = nays)::INT), 4) AS VARCHAR)
FROM {{ ref('fact_vote') }}
WHERE has_roll_call
GROUP BY session_code
HAVING avg((roll_yea = yeas AND roll_nay = nays)::INT) < 0.98

UNION ALL
-- [6] Every member vote on a roll call has a party; the Speaker's H0000 gets it from a
--     sourced override row per session (D-43).
SELECT 'roll_call_member_without_party', v.roll_session_code || ' ' || v.member_key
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
  -- the live session is checked in fact_vote_live.sql (warn), so a new member LegiScan does
  -- not list yet cannot stop the hourly build (invariant 9: stale, not blocked)
  AND v.roll_session_code <> (SELECT max(session_code) FROM {{ ref('dim_session') }})
GROUP BY ALL

UNION ALL
-- [7] A record line ("VOTE: ...") is paired with at most one action.
SELECT 'record_line_paired_twice', bill_key || ':' || CAST(record_line_event_seq AS VARCHAR)
FROM {{ ref('fact_vote') }}
WHERE record_line_event_seq IS NOT NULL
GROUP BY bill_key, record_line_event_seq HAVING count(*) > 1
