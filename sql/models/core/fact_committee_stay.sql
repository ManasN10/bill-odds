-- Model:   fact_committee_stay
-- Grain:   one row per (bill, referral): the time a bill spent in one committee, from the event
--          that sent it there to the event that took it out
-- Keys:    unique (bill_key, stay_no)
-- Inputs:  fact_bill_event, fact_vote, dim_committee_crosswalk, dim_bill, dim_session
-- Leakage: a stay row is built from the bill's whole history (exit_*, n_votes, the kill flags
--          below), so a feature must never read those columns directly. Features read a stay
--          only through as-of predicates on dated columns: entry_date <= d, and "still open at
--          d" as (exit_date IS NULL OR exit_date > d) AND d <= stage_deadline. stage_deadline
--          uses scheduled dates only (crossover, committee deadline, scheduled adjournment),
--          never the realized ones (D-43). The marts may read every column: they describe
--          closed sessions (D-45).
--
-- Why this table exists. fact_bill_event names the committee an action mentions (D-40), but
-- "Reported from General Laws and referred to Appropriations" mentions two, and subcommittee
-- rows name none. A stay ties every event between a referral and the next exit to the
-- committee the bill was actually sitting in, which the committee marts (kill rate, no-vote
-- deaths, days to first hearing) and the committee features (current committee, backlog) need.
-- Known gap: a floor "Motion to rerefer to committee agreed to" names no committee, so it opens
-- no stay (246 rows in 2016-2027); the bill's stay timeline resumes at its next named referral.

-- [1] What: the bill's events, in order. | Why: stays are cut from this sequence.
--     | Edge cases: provisional 2027 events are included; they carry event types like any other.
WITH ev AS (
    SELECT bill_key, session_code, event_seq, event_date, actor_marker AS marker, event_type,
           committee_family_key, raw_text
    FROM {{ ref('fact_bill_event') }}
),

-- [2] What: the committee an event sends the bill to, if any.
--     | Why: "Referred to Committee on X" names its destination as its committee; "Rereferred to
--       Y", "Reported from X and referred to Y", "Referred from X and referred to Y", "Motion to
--       rerefer to Y agreed to" and "Recommitted to Y" name it after "to". The name is resolved
--       through the same reviewed list as fact_bill_event (dim_committee_crosswalk), in the
--       chamber that acted. | Edge cases: "Rereferred from X (11-Y 0-N)" names no destination,
--       so it only ends the stay in X; LegiScan writes the "Rereferred to Y" row next to it.
--       Subcommittee recommendations to refer are recommendations, not referrals.
dest_text AS (
    SELECT ev.*,
        nullif(trim(regexp_replace(regexp_replace(
            regexp_extract(raw_text,
                '(?:re)?refer(?:red)? to (?:the )?(?:Committee (?:on|for) )?(?:the )?(.+)$', 1, 'i'),
            '\s+(?:\(.*|agreed to.*|by voice vote.*|pursuant to.*)$', '', 'i'),
            '\s+', ' ', 'g')), '')                                       AS dest_name_text
    FROM ev
    WHERE event_type IN ('rereferred', 'committee_reported', 'committee_reported_amended',
                         'procedural')
),

-- [2b] What: every event that sends a bill into a committee, with the destination's family.
--     | Why: each one opens a stay. | Edge cases: a destination name that the crosswalk does not
--       know opens no stay (the 246 unnamed floor rereferrals, header).
entries AS (
    SELECT e.bill_key, e.event_seq, e.committee_family_key AS dest_key
    FROM ev AS e
    WHERE e.event_type IN ('referred', 'recommitted') AND e.committee_family_key IS NOT NULL
    UNION ALL
    SELECT d.bill_key, d.event_seq, x.committee_family_key AS dest_key
    FROM dest_text AS d
    JOIN {{ ref('dim_committee_crosswalk') }} AS x
      ON x.chamber = d.marker AND lower(x.committee_name) = lower(d.dest_name_text)
),

-- [3] What: boundary events: every entry, plus every event that takes a bill out of whatever
--     committee holds it, with the kind of exit it is.
--     | Why: a stay runs from its entry to the next boundary event, so a new referral ends the
--       previous stay too. The floor events are a safety net: a bill on the floor is no longer
--       in committee even if the "Reported from" row is missing.
--     | Edge cases: "Tabled in X" is not an exit: a tabled bill stays in the committee and is
--       "Left in" it at the deadline. "Continued to <year> Sp. Sess." is not an exit either:
--       the bill stays where it is (D-35). "Reported from X and referred to Y" is both the exit
--       from X (kind reported) and the entry into Y.
boundaries AS (
    SELECT e.bill_key, e.event_seq, e.event_date, e.raw_text,
        n.dest_key,
        CASE
            WHEN e.event_type = 'committee_reported'          THEN 'reported'
            WHEN e.event_type = 'committee_reported_amended'  THEN 'reported_amended'
            WHEN e.event_type = 'discharged'                  THEN 'discharged'
            WHEN e.event_type IN ('left_in_committee', 'committee_pbi', 'committee_defeated',
                                  'committee_failed_to_report', 'no_further_action')
                                                              THEN 'killed'
            WHEN e.event_type = 'continued'                   THEN 'continued'
            WHEN e.event_type = 'incorporated'                THEN 'incorporated'
            WHEN e.event_type = 'stricken'                    THEN 'withdrawn'
            WHEN e.event_type IN ('passed_chamber', 'floor_defeated', 'enrolled')
                                                              THEN 'floor'
            ELSE 'rereferred'
        END                                                                AS exit_kind
    FROM ev AS e
    LEFT JOIN entries AS n ON n.bill_key = e.bill_key AND n.event_seq = e.event_seq
    WHERE n.bill_key IS NOT NULL
       OR e.event_type IN ('committee_reported', 'committee_reported_amended', 'discharged',
                           'left_in_committee', 'committee_pbi', 'committee_defeated',
                           'committee_failed_to_report', 'no_further_action', 'continued',
                           'incorporated', 'stricken', 'passed_chamber', 'floor_defeated',
                           'enrolled')
),

-- [4] What: each entry with its exit, the next boundary event of the same bill.
--     | Why: event_seq is a total order within a bill (D-22, D-35), so "next" is exact even when
--       several actions share a date. | Edge cases: a stay with no later boundary is open (live
--       bills) or was ended by a deadline (implicit deaths).
paired AS (
    SELECT bill_key, event_seq, dest_key,
           lead(event_seq) OVER w                                          AS exit_seq
    FROM boundaries
    WINDOW w AS (PARTITION BY bill_key ORDER BY event_seq
                 ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)
),

-- [4b] What: only the entries (boundaries that open a stay), numbered per bill. | Why: a stay is
--     an entry plus its exit. | Edge cases: stay_no follows event_seq, so it uses only earlier
--     entries.
stays AS (
    SELECT bill_key, event_seq AS entry_seq, dest_key, exit_seq,
           row_number() OVER (PARTITION BY bill_key ORDER BY event_seq
                              ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS stay_no
    FROM paired
    WHERE dest_key IS NOT NULL
),

-- [5] What: votes and subcommittee actions inside each stay's event window.
--     | Why: subcommittee rows name no committee, and committee votes are needed per stay for
--       the no-vote-death and party-line metrics. | Edge cases: the window is (entry, exit]:
--       the exit event itself ("Reported from X (12-Y 3-N)") is the committee's vote.
window_votes AS (
    SELECT s.bill_key, s.stay_no,
           count(*)                                                       AS n_votes,
           count(*) FILTER (WHERE v.has_roll_call AND v.is_party_line IS NOT NULL)
                                                                          AS n_votes_party_known,
           count(*) FILTER (WHERE v.is_party_line)                        AS n_party_line_votes
    FROM stays AS s
    JOIN {{ ref('fact_vote') }} AS v
      ON v.bill_key = s.bill_key
     AND v.vote_stage IN ('committee', 'subcommittee')
     AND v.event_seq > s.entry_seq
     AND v.event_seq <= coalesce(s.exit_seq, 2147483647)
    GROUP BY s.bill_key, s.stay_no
),

-- [5b] What: per stay, the first (sub)committee action and whether a subcommittee acted or
--     recommended a kill. | Why: the mart's days-to-first-action and subcommittee-kill metrics.
--     | Edge cases: the same (entry, exit] window as window_votes.
window_events AS (
    SELECT s.bill_key, s.stay_no,
           -- the first event that needs a meeting: a (sub)committee recommendation or decision
           min(e.event_date) FILTER (WHERE e.event_type IN (
                'subcommittee_report', 'subcommittee_report_amended', 'subcommittee_table',
                'subcommittee_pbi', 'subcommittee_strike', 'subcommittee_failed',
                'subcommittee_continue', 'subcommittee_incorporate', 'subcommittee_refer',
                'subcommittee_other', 'committee_reported', 'committee_reported_amended',
                'committee_pbi', 'committee_defeated', 'committee_tabled',
                'committee_failed_to_report', 'continued', 'incorporated'))
                                                                          AS first_action_date,
           bool_or(e.event_type IN ('subcommittee_table', 'subcommittee_pbi',
                                    'subcommittee_strike', 'subcommittee_failed',
                                    'subcommittee_continue', 'subcommittee_incorporate'))
                                                                          AS has_subcommittee_kill_rec,
           bool_or(e.event_type LIKE 'subcommittee_%')                    AS has_subcommittee_action
    FROM stays AS s
    JOIN ev AS e
      ON e.bill_key = s.bill_key
     AND e.event_seq > s.entry_seq
     AND e.event_seq <= coalesce(s.exit_seq, 2147483647)
    GROUP BY s.bill_key, s.stay_no
)

-- [6] What: one row per stay, with dates, exit kind and the scheduled deadline it faced.
--     | Why: stage_deadline is the last day a bill can leave this committee alive: crossover in
--       its own chamber, the committee action deadline (or the scheduled adjournment where a
--       session has none) in the other. | Edge cases: carryover and interim referrals before
--       day 1 get the same deadlines; a stay entered after its deadline (special sessions,
--       2021) has a deadline before its entry, which as-of logic reads as "not open".
SELECT
    s.bill_key,
    b.session_code,
    s.stay_no,
    s.dest_key                                                            AS committee_family_key,
    left(s.dest_key, 1)                                                   AS committee_chamber,
    cw.is_money_committee,
    left(s.dest_key, 1) = b.chamber_of_origin                             AS is_origin_chamber,
    en.event_date                                                         AS entry_date,
    s.entry_seq,
    ex.event_date                                                         AS exit_date,
    s.exit_seq,
    coalesce(ex.exit_kind, 'none')                                        AS exit_kind,
    coalesce(regexp_matches(ex.raw_text, 'substitute', 'i'), FALSE)       AS exit_with_substitute,
    CASE WHEN left(s.dest_key, 1) = b.chamber_of_origin THEN ds.crossover_date
         WHEN ds.committee_action_deadline IS NOT NULL THEN ds.committee_action_deadline
         -- a schedule revised before the day-1 end (2021, D-49) moves the deadline. Using the
         -- revised date outright is still as of d: the deadline is only ever read as "d is
         -- past it", which on any d past the day-1 end is a day the revision was public.
         WHEN ds.schedule_revised_on <= ds.scheduled_adjournment_date
             THEN ds.revised_adjournment_date
         ELSE ds.scheduled_adjournment_date
    END                                                                   AS stage_deadline,
    we.first_action_date,
    coalesce(wv.n_votes, 0)                                               AS n_votes,
    coalesce(wv.n_votes_party_known, 0)                                   AS n_votes_party_known,
    coalesce(wv.n_party_line_votes, 0)                                    AS n_party_line_votes,
    coalesce(we.has_subcommittee_action, FALSE)                           AS has_subcommittee_action,
    coalesce(we.has_subcommittee_kill_rec, FALSE)                         AS has_subcommittee_kill_rec,
    s.stay_no = max(s.stay_no) OVER (PARTITION BY s.bill_key)             AS is_last_stay
FROM stays AS s
JOIN {{ ref('dim_bill') }} AS b ON b.bill_key = s.bill_key
JOIN {{ ref('dim_session') }} AS ds ON ds.session_code = b.session_code
JOIN ev AS en ON en.bill_key = s.bill_key AND en.event_seq = s.entry_seq
LEFT JOIN boundaries AS ex ON ex.bill_key = s.bill_key AND ex.event_seq = s.exit_seq
LEFT JOIN (SELECT DISTINCT committee_family_key, is_money_committee
           FROM {{ ref('dim_committee_crosswalk') }}) AS cw
  ON cw.committee_family_key = s.dest_key
LEFT JOIN window_votes AS wv ON wv.bill_key = s.bill_key AND wv.stay_no = s.stay_no
LEFT JOIN window_events AS we ON we.bill_key = s.bill_key AND we.stay_no = s.stay_no
