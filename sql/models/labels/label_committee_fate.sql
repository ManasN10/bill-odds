-- Model:   label_committee_fate
-- Grain:   one row per (bill_key, committee_family_key) the bill was referred to
-- Keys:    unique (bill_key, committee_family_key)
-- Inputs:  fact_committee_stay, label_bill_outcome, dim_bill
-- Leakage: a label table: it judges each committee visit by the bill's FINAL outcome. Only
--          mart_committee_bi (whole sessions) and the prior-session committee rates in
--          feat_bill_day (sessions strictly before the row's session) may read it (D-45, D-46).
--
-- Population. In-scope HB/SB without carryovers (a carryover's committee work belongs to the
-- session it was filed in, D-24). A bill counts once per committee even if it entered twice.
--
-- Definitions.
--   is_killed            the bill's LAST committee stay was here, it ended "Left in", passed by
--                        indefinitely, defeated, failed to report, "no further action",
--                        continued, or had no exit at all (it died at the deadline, often after
--                        "Tabled"), and the bill's final outcome is failed or continued. A bill
--                        that left this committee and died elsewhere is not a kill here, and a
--                        bill passed by indefinitely, then reconsidered and passed, is not a
--                        kill at all (D-27). Withdrawn (stricken at the patron's request) and
--                        incorporated bills are not kills.
--   is_no_vote_death     killed with no recorded vote (no tally) in the committee or its
--                        subcommittees during that last stay. A voice vote is not recorded.
--   is_killed_in_subcommittee  killed after a subcommittee recommended tabling, passing by
--                        indefinitely, striking, continuing, incorporating or not reporting.
--   is_reported*         any stay here ended with a report; *_amended "with amendment(s)" or
--                        "with substitute"; *_substitute with a substitute.

-- [1] What: stays of in-scope, non-carryover bills, with each bill's final outcome.
--     | Why: kills are judged against the final outcome. | Edge cases: live bills are 'open',
--       so they are never killed until resolved.
WITH st AS (
    SELECT s.bill_key, s.session_code, s.committee_family_key, s.exit_kind,
           s.exit_with_substitute, s.n_votes, s.has_subcommittee_kill_rec, s.is_last_stay,
           o.terminal_class
    FROM {{ ref('fact_committee_stay') }} AS s
    JOIN {{ ref('dim_bill') }} AS b ON b.bill_key = s.bill_key
    JOIN {{ ref('label_bill_outcome') }} AS o ON o.bill_key = s.bill_key
    WHERE b.is_in_scope AND NOT b.is_carryover
),

-- [2] What: whether the bill died in committee at its last stay. | Why: shared by three flags.
--     | Edge cases: see the header.
flagged AS (
    SELECT *,
        is_last_stay AND exit_kind IN ('killed', 'continued', 'none')
            AND terminal_class IN ('failed', 'continued')                     AS died_here
    FROM st
)

SELECT
    bill_key,
    session_code,
    committee_family_key,
    bool_or(died_here)                                                         AS is_killed,
    bool_or(died_here AND n_votes = 0)                                         AS is_no_vote_death,
    bool_or(died_here AND has_subcommittee_kill_rec)                           AS is_killed_in_subcommittee,
    bool_or(exit_kind = 'continued')                                           AS is_continued,
    bool_or(exit_kind = 'incorporated')                                        AS is_incorporated,
    bool_or(exit_kind = 'withdrawn')                                           AS is_withdrawn,
    bool_or(exit_kind IN ('reported', 'reported_amended'))                     AS is_reported,
    bool_or(exit_kind = 'reported_amended')                                    AS is_reported_amended,
    bool_or(exit_kind = 'reported_amended' AND exit_with_substitute)           AS is_reported_substitute
FROM flagged
GROUP BY bill_key, session_code, committee_family_key
