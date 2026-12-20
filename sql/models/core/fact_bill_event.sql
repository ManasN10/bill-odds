-- Model:   fact_bill_event
-- Grain:   one row per bill action (History, LegiScan history, or a provisional 2027 event)
-- Keys:    unique (bill_key, event_seq)
-- Inputs:  stg_history_unified, stg_action_match, dim_committee_crosswalk
-- Leakage: rows are dated actions; features must filter event_date <= snapshot_date, and live
--          replays must also filter first_seen_utc <= the snapshot time (provisional rows).
--          terminal_class here means "looks terminal": a later event can undo it (D-27), so
--          only label_bill_outcome says how a bill ended. Never features (they identify the
--          source or era, D-29): source, source_era, source_session_code, is_provisional,
--          n_continuation_rows, matched_pattern, committee_id, vote_id, source_refid (NULL or
--          shaped differently by era), committee_name and committee_name_text (renames are
--          era-specific: "Judiciary" is 2020-2023). Features use committee_family_key only.
--          tally_abstain is NULL unless the text prints "n-A", a habit that varies by era.
--
-- The event log every label, mart and feature reads. Each action carries the seed's
-- classification (event_type, milestone, terminal_class) and the ids LIS attached to it.

-- [1] What: attach the seed classification to every action.
--     | Why: classification is computed once per distinct string in stg_action_match.
--     | Edge cases: unmatched text keeps event_type NULL here; tests fail on it for training
--       sessions (unmapped_actions) and warn for the live session.
WITH classified AS (
    SELECT h.*, m.normalized_text, m.matched_pattern, m.event_type, m.milestone,
           m.terminal_class, m.is_vote_bearing
    FROM {{ ref('stg_history_unified') }} AS h
    LEFT JOIN {{ ref('stg_action_match') }} AS m USING (marker, action_text)
),

-- [1b] What: the committee an action names, read from its text, then cleaned.
--     | Why: committee ids exist only on new-era rows (2025 on, History_refid); every era
--       names the committee in the text ("Reported from Courts of Justice (12-Y 3-N)", "Left
--       in Appropriations", "Referred to Committee for the Judiciary"), so text gives one
--       method for 2016-2027 (D-40). The name maps to a stable committee_family through
--       dim_committee_crosswalk. | Edge cases: the first committee is kept from "Reported from
--       X and referred to Y" and "Rereferred from X to Y"; subcommittee actions name no
--       committee and stay NULL.
named AS (
    SELECT *,
        nullif(trim(regexp_replace(regexp_replace(regexp_replace(
            regexp_extract(action_text,
                '^(?:Referred to (?:Committee (?:on|for) )?|Rereferred (?:to|from) |Referred from |'
                || 'Reported (?:without recommendation )?from |'
                || 'Failed to report (?:\(defeated\) )?(?:in|from) |Passed by indefinitely in |'
                || 'Tabled in |Continued\s+(?:pursuant to House Rule 22 )?to (?:next session|[0-9]{4})'
                || '(?: with (?:amendment\(s\)|substitute))?\s+in |Left in |'
                || 'Discharged from (?:Committee (?:on|for) )?|Incorporated by |Recommitted to |'
                || 'Stricken (?:at (?:the )?request of patron in|from docket by) )'
                || '\s*(.+?)(?:\s+\(.*|\s+with .*|\s+by voice vote.*|\s*)$', 1, 'i'),
            '^(?:Committee (?:on |for )?|the )', '', 'i'),
            '\s+(?:and\s+(?:re)?referred\s+to\s|to\s|pursuant to\s|without recommendation\b).*$', '', 'i'),
            '\s+', ' ', 'g')), '')                               AS committee_name_text
    FROM classified
),

-- [1c] What: resolve the committee to the reviewed name list, from the text only.
--     | Why: a name not in the seed must not silently become a new committee (test
--       dim_committee [6]). No fallback to the LIS committee id: only 2025-on rows carry one,
--       so it would fill the column for the new era alone (D-29); it added 17 rows.
--     | Edge cases: the key is the committee the action *names*; for "Reported from X and
--       referred to Y" that is X, not the committee holding the bill afterwards.
resolved AS (
    SELECT n.*,
           bn.committee_name,
           bn.committee_family_key
    FROM named AS n
    LEFT JOIN {{ ref('dim_committee_crosswalk') }} AS bn
      ON bn.chamber = n.marker AND lower(bn.committee_name) = lower(n.committee_name_text)
)

-- [2] What: decode ids and tallies.
--     | Why: History_refid holds different things on different rows (RECON): a committee id
--       on referrals ("H14"), a vote id on recorded votes ("H14V2610034", "SV901",
--       "26110262"), the surviving bill on new-era "Incorporated by" rows. Tallies are read
--       from the action text, which every source has (D-29, D-32). | Edge cases: agenda ids
--       (4 digits), draft ids ("26101997D") and FIS ids ("HB1F122") are none of these.
SELECT
    bill_key,
    session_code,
    bill_number,
    CAST(event_seq AS INTEGER)                                     AS event_seq,
    event_date,
    CASE WHEN marker IN ('H', 'S') THEN marker END                 AS chamber,
    marker                                                         AS actor_marker,
    event_type,
    milestone,
    terminal_class,
    is_vote_bearing,
    CASE WHEN regexp_matches(source_refid, '^[HS][0-9]{2}$') THEN source_refid END
                                                                   AS committee_id,
    committee_name_text,
    committee_name,
    committee_family_key,
    CASE WHEN regexp_matches(source_refid, '^([HS][0-9]*V[0-9]+|[0-9]{7,8})$') THEN source_refid END
                                                                   AS vote_id,
    TRY_CAST(regexp_extract(action_text, '\(\s*(\d+)\s*-\s*Y\s+\d+\s*-\s*N', 1) AS INTEGER)
                                                                   AS tally_yes,
    TRY_CAST(regexp_extract(action_text, '\(\s*\d+\s*-\s*Y\s+(\d+)\s*-\s*N', 1) AS INTEGER)
                                                                   AS tally_no,
    TRY_CAST(regexp_extract(action_text, '\(\s*\d+\s*-\s*Y\s+\d+\s*-\s*N\s+(\d+)\s*-\s*A', 1) AS INTEGER)
                                                                   AS tally_abstain,
    CASE WHEN event_type = 'incorporated' THEN
        coalesce(
            CASE WHEN regexp_matches(source_refid, '^(HB|SB)[0-9]+$') THEN source_refid END,
            nullif(replace(regexp_extract(action_text, '\(((?:HB|SB)\s*[0-9]+)', 1), ' ', ''), ''))
    END                                                            AS incorporated_into_number,
    CASE WHEN event_type IN ('governor_approved', 'enacted_reenrolled', 'law_without_signature',
                             'chapter_text', 'chapter_text_reprinted') THEN
        TRY_CAST(coalesce(nullif(regexp_extract(action_text, 'Chapter\s*(\d+)', 1), ''),
                          nullif(regexp_extract(action_text, 'CHAP0*(\d+)', 1), '')) AS INTEGER)
    END                                                            AS chapter_number,
    action_text                                                    AS raw_text,
    normalized_text,
    matched_pattern,
    source_refid,
    CASE WHEN is_provisional THEN 'provisional'
         WHEN source = 'history_correction' THEN 'correction'
         ELSE 'history' END                                     AS source,
    source_era,
    source_session_code,
    is_provisional,
    first_seen_utc
FROM resolved
