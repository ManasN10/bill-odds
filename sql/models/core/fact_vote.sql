-- Model:   fact_vote
-- Grain:   one row per recorded vote on a bill: an event with a "(n-Y n-N)" tally
-- Keys:    unique (bill_key, event_seq)
-- Inputs:  fact_bill_event, dim_bill, dim_session, dim_member, dim_member_crosswalk,
--          stg_roll_call_votes,
--          stg_legiscan_roll_calls
-- Leakage: a vote is known on event_date; features must filter event_date <= snapshot_date.
--          roll_source, vote_id_format and has_roll_call describe the source, never features
--          (D-29); vote counts come from the text so every era has them. The party columns
--          and is_party_line are NULL without a roll call, and match rates differ by era and
--          vote_stage (91.9-99.9% per session), so a feature on them must first show similar
--          per-stage rates across eras. The Speaker's vote (H0000, LIS 2023-2024) takes
--          its party from a sourced override row, as LegiScan's Speaker has one (D-43). Unpaired "VOTE:" lines exist only in legacy
--          LIS and LegiScan, so a count of votes per bill differs by era.
--
-- Counts (yeas, nays, abstentions) come from the tally in the action text (D-29). The party
-- breakdown comes from the member-level roll call, when one matches (D-32, D-41):
--   LIS (2023-2027): the event's vote id is a Vote.csv id. Ids restart every year, so a
--     carried-over bill's interim votes (dated before day 1) are looked up only in the
--     previous session's Vote.csv, and every other vote only in its own session's file, so a
--     2026 interim vote never switches to a 2027 roll call with a reused id.
--   LegiScan (2016-2022): no shared id; an event matches a roll call on the same bill, date
--     and chamber with the same yea and nay counts (the tally LegiScan prints in the roll
--     call's description); several such votes pair in order.
-- is_party_line: true when at least 90% of the Democrats voting yea or nay voted on one side
-- and at least 90% of the Republicans voting yea or nay voted on the other. Null without a
-- roll call or when either party cast no yea or nay vote.

-- [1] What: tallied events in a chamber. | Why: the vote universe. | Edge cases: governor and
--     conference rows have no chamber and no roll call.
WITH tallied AS (
    SELECT bill_key, session_code, event_seq, event_date, chamber, event_type, committee_family_key,
           tally_yes, tally_no, tally_abstain, vote_id, source_era, source_session_code
    FROM {{ ref('fact_bill_event') }}
    WHERE tally_yes IS NOT NULL AND tally_no IS NOT NULL AND chamber IN ('H', 'S')
),

-- [2] What: pair "VOTE: …" record lines with the action they repeat.
--     | Why: legacy LIS and LegiScan write one floor vote twice ("Passed House (75-Y 24-N)" and
--       "VOTE: PASSAGE (75-Y 24-N)"); counting both doubles the vote. The k-th action and the
--       k-th record line with the same bill, date, chamber and tally are one vote; the action
--       keeps its row and takes the record line's vote id if it has none.
--     | Edge cases: a record line with no matching action stays as its own vote.
numbered AS (
    SELECT *,
           event_type = 'vote_record'                              AS is_record_line,
           row_number() OVER (
               PARTITION BY bill_key, event_date, chamber, tally_yes, tally_no,
                            event_type = 'vote_record'
               ORDER BY event_seq
               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)   AS k
    FROM tallied
),
-- [2b] What: actions and their record lines merged into one vote each (the k-th with the k-th).
--     | Why: see [2]. | Edge cases: an unpaired record line stays as a vote of its own, which is
--       why the features leave event_type 'vote_record' out (D-46).
votes AS (
    SELECT a.bill_key, a.session_code, a.event_seq, a.event_date, a.chamber, a.event_type,
           a.committee_family_key, a.tally_yes, a.tally_no,
           coalesce(a.tally_abstain, r.tally_abstain)              AS tally_abstain,
           coalesce(a.vote_id, r.vote_id)                          AS vote_id,
           a.source_era, a.source_session_code,
           r.event_seq                                             AS record_line_event_seq
    FROM numbered AS a
    LEFT JOIN numbered AS r
      ON r.is_record_line AND r.bill_key = a.bill_key AND r.event_date = a.event_date
     AND r.chamber = a.chamber AND r.tally_yes = a.tally_yes AND r.tally_no = a.tally_no
     AND r.k = a.k
    WHERE NOT a.is_record_line
    UNION ALL
    SELECT r.bill_key, r.session_code, r.event_seq, r.event_date, r.chamber, r.event_type,
           r.committee_family_key, r.tally_yes, r.tally_no, r.tally_abstain, r.vote_id,
           r.source_era, r.source_session_code, CAST(NULL AS INTEGER)
    FROM numbered AS r
    WHERE r.is_record_line
      AND NOT EXISTS (SELECT 1 FROM numbered AS a
                      WHERE NOT a.is_record_line AND a.bill_key = r.bill_key
                        AND a.event_date = r.event_date AND a.chamber = r.chamber
                        AND a.tally_yes = r.tally_yes AND a.tally_no = r.tally_no AND a.k = r.k)
),

-- [3] What: the vote-id format, one explicit pattern per kind (D-32). | Why: an unknown format
--     in a training session fails the test; in 2027 it warns. | Edge cases: committee numbers
--     can be one digit ("S5V2819").
formatted AS (
    SELECT *,
        CASE
            WHEN vote_id IS NULL THEN NULL
            WHEN regexp_matches(vote_id, '^[HS]V[0-9]{1,4}$') THEN 'floor'
            WHEN regexp_matches(vote_id, '^[0-9]{7,8}$') THEN 'house_floor_numeric'
            WHEN regexp_matches(vote_id, '^[HS][0-9]{1,2}V[0-9]{1,4}$') THEN 'committee_short'
            WHEN regexp_matches(vote_id, '^[HS][0-9]{4}V[0-9]{1,4}$') THEN 'subcommittee_short'
            WHEN regexp_matches(vote_id, '^[HS][0-9]{2}V[0-9]{7}$') THEN 'committee_long'
            WHEN regexp_matches(vote_id, '^[HS][0-9]{5}V[0-9]{7}$') THEN 'subcommittee_long'
            ELSE 'unknown'
        END                                                        AS vote_id_format
    FROM votes
),

-- [4] What: LIS roll calls that exist, by session and vote id. | Why: a History vote id is
--     matched only if Vote.csv has it. | Edge cases: DISTINCT, as a roll call has a row per member.
lis_rolls AS (
    SELECT DISTINCT roll_session_code, vote_id, roll_key
    FROM {{ ref('stg_roll_call_votes') }}
    WHERE roll_source = 'lis'
),

-- [5] What: the previous session of a carried-over bill, for interim votes.
--     | Why: a 2027 bill continued from 2026 has 2026 committee votes in its history, whose
--       ids are in 2026's Vote.csv. | Edge cases: only events before the session's day 1.
interim AS (
    SELECT f.bill_key, f.event_seq, b.carryover_from_session_code
    FROM formatted AS f
    JOIN {{ ref('dim_bill') }} AS b USING (bill_key)
    JOIN {{ ref('dim_session') }} AS s ON s.session_code = f.session_code
    WHERE b.is_carryover AND f.event_date < s.day_1
),

-- [6] What: LegiScan roll calls paired to events in order.
--     | Why: same bill, date, chamber and counts can occur more than once (reading dispensed
--       and passage, both 40-0); the k-th event pairs with the k-th roll call.
--       | Edge cases: only events with a text tally can pair (D-29, D-41).
ls_events AS (
    SELECT bill_key, event_seq, event_date, chamber, tally_yes, tally_no,
           row_number() OVER (PARTITION BY bill_key, event_date, chamber, tally_yes, tally_no
                              ORDER BY event_seq
                              ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS k
    FROM formatted
    WHERE source_era = 'legiscan'
),
-- [6b] What: LegiScan roll calls numbered the same way as ls_events. | Why: the k-th pairs
--     with the k-th. | Edge cases: ordered by roll_call_id, LegiScan's own order.
ls_rolls AS (
    SELECT roll_key, bill_key, roll_date, chamber, tally_yea AS yea, tally_nay AS nay,
           row_number() OVER (PARTITION BY bill_key, roll_date, chamber, tally_yea, tally_nay
                              ORDER BY roll_call_id
                              ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS k
    FROM {{ ref('stg_legiscan_roll_calls') }}
),
-- [6c] What: the event each LegiScan roll call belongs to. | Why: gives the vote its member
--     list (party splits). | Edge cases: a roll call whose counts match no event stays unmatched,
--     and that vote has has_roll_call = false (D-32, D-41).
ls_match AS (
    SELECT e.bill_key, e.event_seq, r.roll_key
    FROM ls_events AS e
    JOIN ls_rolls AS r
      ON r.bill_key = e.bill_key AND r.roll_date = e.event_date AND r.chamber = e.chamber
     AND r.yea = e.tally_yes AND r.nay = e.tally_no AND r.k = e.k
),

-- [7] What: each vote's roll call, if any. | Why: one roll key whatever the source.
--     | Edge cases: LIS by id, LegiScan by pairing, interim votes from the prior session.
matched AS (
    SELECT f.*,
           coalesce(lm.roll_key, ls.roll_key, lp.roll_key)         AS roll_key,
           CASE WHEN lm.roll_key IS NOT NULL THEN 'legiscan'
                WHEN ls.roll_key IS NOT NULL OR lp.roll_key IS NOT NULL THEN 'lis' END
                                                                   AS roll_source
    FROM formatted AS f
    LEFT JOIN ls_match AS lm USING (bill_key, event_seq)
    LEFT JOIN interim AS i USING (bill_key, event_seq)
    LEFT JOIN lis_rolls AS ls
      ON f.source_era <> 'legiscan' AND i.bill_key IS NULL
     AND ls.roll_session_code = f.source_session_code AND ls.vote_id = f.vote_id
    LEFT JOIN lis_rolls AS lp
      ON f.source_era <> 'legiscan' AND i.bill_key IS NOT NULL
     AND lp.roll_session_code = i.carryover_from_session_code AND lp.vote_id = f.vote_id
),

-- [8] What: party counts per roll call. | Why: the party breakdown. | Edge cases: a LIS
--     member goes through dim_member_crosswalk to the person, then to that person's party in
--     the roll call's session, so a member who changed chambers mid-session (Bagby 2023,
--     Bennett-Parker 2026) still resolves; an unmatched member counts in n_members_unmatched
--     and in no party.
roll_party AS (
    SELECT
        v.roll_key,
        count(*) FILTER (WHERE coalesce(m.party, o.party) = 'D' AND v.position = 'yea') AS d_yea,
        count(*) FILTER (WHERE coalesce(m.party, o.party) = 'D' AND v.position = 'nay') AS d_nay,
        count(*) FILTER (WHERE coalesce(m.party, o.party) = 'R' AND v.position = 'yea') AS r_yea,
        count(*) FILTER (WHERE coalesce(m.party, o.party) = 'R' AND v.position = 'nay') AS r_nay,
        count(*) FILTER (WHERE v.position = 'yea')                       AS roll_yea,
        count(*) FILTER (WHERE v.position = 'nay')                       AS roll_nay,
        count(*) FILTER (WHERE coalesce(m.party, o.party) IS NULL)       AS n_members_unmatched
    FROM {{ ref('stg_roll_call_votes') }} AS v
    LEFT JOIN {{ ref('dim_member_crosswalk') }} AS x
      ON v.roll_source = 'lis' AND x.member_id = v.member_key
    LEFT JOIN {{ ref('dim_member') }} AS m
      ON m.session_code = v.roll_session_code
     AND m.person_key = CASE WHEN v.roll_source = 'lis'
                             THEN coalesce(CAST(x.people_id AS VARCHAR), 'lis:' || x.member_id)
                             ELSE v.member_key END
    -- a LIS vote key that is no member (the Speaker's H0000) takes its party from a sourced
    -- override row for that session, never a dim_member row (D-43)
    LEFT JOIN {{ ref('member_party_overrides') }} AS o
      ON v.roll_source = 'lis' AND x.member_id IS NULL
     AND o.session_code = v.roll_session_code AND o.person_key = 'lis:' || v.member_key
    GROUP BY v.roll_key
)

SELECT
    x.bill_key,
    x.session_code,
    x.event_seq,
    x.event_date,
    x.chamber,
    x.event_type,
    CASE
        WHEN x.event_type LIKE 'subcommittee%' THEN 'subcommittee'
        WHEN x.committee_family_key IS NOT NULL THEN 'committee'
        ELSE 'floor'
    END                                                            AS vote_stage,
    x.committee_family_key,
    x.tally_yes                                                    AS yeas,
    x.tally_no                                                     AS nays,
    x.tally_abstain                                                AS abstentions,
    x.vote_id,
    x.vote_id_format,
    x.record_line_event_seq,
    x.roll_key IS NOT NULL                                         AS has_roll_call,
    x.roll_source,
    x.roll_key,
    p.roll_yea,
    p.roll_nay,
    p.d_yea,
    p.d_nay,
    p.r_yea,
    p.r_nay,
    p.n_members_unmatched,
    CASE
        WHEN x.roll_key IS NULL OR p.d_yea + p.d_nay = 0 OR p.r_yea + p.r_nay = 0 THEN NULL
        ELSE (p.d_yea >= 0.9 * (p.d_yea + p.d_nay) AND p.r_nay >= 0.9 * (p.r_yea + p.r_nay))
          OR (p.d_nay >= 0.9 * (p.d_yea + p.d_nay) AND p.r_yea >= 0.9 * (p.r_yea + p.r_nay))
    END                                                            AS is_party_line,
    x.source_era
FROM matched AS x
LEFT JOIN roll_party AS p USING (roll_key)
