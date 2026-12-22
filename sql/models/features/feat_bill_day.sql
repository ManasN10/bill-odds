-- Model:   feat_bill_day
-- Grain:   one row per (bill_key, snapshot_date), the rows of spine_bill_day
-- Keys:    unique (bill_key, snapshot_date)
-- Inputs:  spine_bill_day, dim_bill, dim_session, dim_member, fact_bill_event, fact_vote,
--          fact_committee_stay, label_bill_outcome and label_committee_fate (earlier sessions
--          only, for the prior rates)
-- Leakage: every feature is as of the END of snapshot_date d (invariant 1):
--          * event-based features read events with event_date <= d, through ASOF joins on
--            per-(bill, date) running totals, never a bill's whole history;
--          * a committee stay is read only through entry_date <= d and "still open at d"
--            (no exit dated <= d, and d on or before its scheduled deadline);
--          * calendar features use scheduled dates only (crossover, committee deadline,
--            scheduled_adjournment_date), never the realized adjournment (D-43);
--          * prior rates read labels of sessions strictly before the row's session, and only
--            sessions the gate allows (D-28, D-46);
--          * no label column, resolution date, source column or LIS/LegiScan current-state
--            field appears here (model/forbidden_columns.yaml; tests/test_feature_registry.py).
--          Every column is registered in model/feature_registry.yaml with its as-of rule.
--
-- Only features whose source is valid, the same way, in every training session (D-29) are
-- computed here; the registry lists the excluded candidates and why.

-- The contract in features.yml is enforced in every build except the canary build, whose extra
-- leaky columns are not in the contract by design (D-53).
{{ config(contract={'enforced': not var('inject_canary')}) }}

-- [1] What: the spine with the bill's static facts and its session's scheduled calendar.
--     | Why: calendar and patron features need them on every row. | Edge cases: a session with
--       no committee action deadline (2021) uses the scheduled adjournment for that feature.
WITH sp AS (
    SELECT
        s.bill_key, s.session_code, s.snapshot_date, s.first_seen_date, s.session_day, s.phase,
        b.chamber_of_origin, b.is_prefiled, b.chief_patron_id,
        ds.session_year, ds.scheduled_length_days, ds.can_continue_bills,
        {{ scheduled_length_as_of('ds', 's.snapshot_date') }}               AS scheduled_length_as_of,
        ds.is_unified_government, ds.house_majority, ds.senate_majority, ds.governor_party,
        ds.crossover_date,
        coalesce(ds.committee_action_deadline,
                 {{ scheduled_end_as_of('ds', 's.snapshot_date') }})        AS committee_deadline,
        {{ scheduled_end_as_of('ds', 's.snapshot_date') }}                  AS scheduled_adjournment_date
    FROM {{ ref('spine_bill_day') }} AS s
    JOIN {{ ref('dim_bill') }} AS b ON b.bill_key = s.bill_key
    JOIN {{ ref('dim_session') }} AS ds ON ds.session_code = s.session_code
),

-- [2] What: the sessions whose labels the prior rates may read.
--     | Why: the overlap-check gate (D-28): until it passes, LegiScan sessions feed nothing in
--       the feature layer, priors included. | Edge cases: with the gate closed, 2023 rows have
--       no earlier allowed session, so their prior rates are NULL.
allowed_sessions AS (
    SELECT DISTINCT session_code
    FROM {{ ref('dim_bill') }}
    WHERE {{ 'TRUE' if var('include_legiscan_sessions') else 'FALSE' }} OR source = 'lis'
),

-- [3] What: per (bill, event date): counted events, amendment events, substitutes and the
--     highest milestone reached that day.
--     | Why: one row per (bill, date) makes the running totals below exact under ties (many
--       actions share a date) and gives ASOF a unique match. | Edge cases: only event types
--       that appear at similar per-bill rates in all three eras are counted (D-46): era-only
--       wordings such as "Placed on ... Agenda" (blob only), impact statements (LIS only),
--       "VOTE:" record lines (not in the blob) and passed-by-for-the-day or procedural rows
--       (3-5 times as frequent in the blob) would make counts reveal the era. Floor amendments
--       are out too: the blob's "Senator X Substitute agreed to" is a floor_amendment while the
--       legacy "Substitute by Delegate X" is a floor_substitute, and floor_amendment also holds
--       rejected and withdrawn amendments.
ev_day AS (
    SELECT
        e.bill_key, e.event_date,
        count(*) FILTER (WHERE e.event_type IN (
            'referred', 'rereferred', 'assigned_subcommittee', 'subcommittee_report',
            'subcommittee_report_amended', 'subcommittee_table', 'subcommittee_pbi',
            'subcommittee_strike', 'subcommittee_continue', 'subcommittee_incorporate',
            'subcommittee_failed', 'committee_reported', 'committee_reported_amended',
            'committee_pbi', 'committee_defeated', 'committee_tabled', 'left_in_committee',
            'continued', 'incorporated', 'stricken', 'discharged', 'read_first', 'read_second',
            'read_third', 'engrossed', 'passed_chamber', 'floor_defeated', 'concurrence_vote', 'conference_report_agreed', 'enrolled', 'governor_approved',
            'vetoed', 'governor_amendments_received', 'governor_amendments_adopted',
            'veto_sustained', 'reenrolled'))                                    AS n_events,
        count(*) FILTER (WHERE e.event_type IN (
            'committee_reported_amended', 'subcommittee_report_amended',
            'conference_amended', 'governor_amendments_received'))             AS n_amend,
        count(*) FILTER (WHERE e.event_type IN ('committee_reported_amended',
                                               'subcommittee_report_amended')
                           AND regexp_matches(e.raw_text, 'substitute', 'i')) AS n_substitute,
        max(CASE e.milestone WHEN 'M1' THEN 1 WHEN 'M2' THEN 2 WHEN 'M3' THEN 3
                             WHEN 'M4' THEN 4 ELSE 0 END)                      AS day_stage
    FROM {{ ref('fact_bill_event') }} AS e
    WHERE e.bill_key IN (SELECT bill_key FROM {{ ref('spine_bill_day') }})
    GROUP BY e.bill_key, e.event_date
),

-- [4] What: running totals per bill up to and including each event date.
--     | Why: an ASOF join then reads "everything up to d" in one lookup.
--     | Edge cases: ROWS frames (not RANGE) are safe here because the rows are already one per
--       date; stage_since is the first date the current maximum stage was reached.
ev_cum AS (
    SELECT bill_key, event_date, n_events_cum, n_amend_cum, n_substitute_cum, stage,
           min(event_date) OVER (PARTITION BY bill_key, stage) AS stage_since
    FROM (
        SELECT bill_key, event_date,
            sum(n_events)     OVER w AS n_events_cum,
            sum(n_amend)      OVER w AS n_amend_cum,
            sum(n_substitute) OVER w AS n_substitute_cum,
            max(day_stage)    OVER w AS stage
        FROM ev_day
        WINDOW w AS (PARTITION BY bill_key ORDER BY event_date
                     ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
    )
),

-- [5] What: per (bill, vote date): the day's last margin and the running vote statistics.
--     | Why: margins come from the tally in the action text, which every source has (D-29,
--       D-41). | Edge cases: a vote with no yeas and no nays has no margin, and
--       last_vote_margin is the latest vote that has one, within a day (arg_max skips NULLs)
--       and across days (IGNORE NULLS in vote_cum); "last" is the highest event_seq of the
--       day, the file order (D-22); unpaired record lines are left out (below).
vote_day AS (
    SELECT bill_key, event_date,
        arg_max(margin, event_seq)                                             AS last_margin,
        min(margin)                                                            AS min_margin,
        count(*) FILTER (WHERE margin < 0.6)                                   AS n_close,
        count(*) FILTER (WHERE vote_stage = 'floor')                           AS n_floor
    FROM (
        SELECT bill_key, event_date, event_seq, vote_stage,
               CAST(yeas AS DOUBLE) / nullif(yeas + nays, 0) AS margin
        FROM {{ ref('fact_vote') }}
        WHERE bill_key IN (SELECT bill_key FROM {{ ref('spine_bill_day') }})
          -- unpaired "VOTE:" record lines exist in legacy LIS and LegiScan only (D-41); kept,
          -- they would count some votes twice in those eras alone (leakage audit, D-46)
          AND event_type NOT IN ('vote_record', 'vote_detail_line')
    )
    GROUP BY bill_key, event_date
),

-- [5b] What: running vote statistics as of each vote date. | Why: ASOF-joined to the spine, the
--     latest row on or before d gives the values at d. | Edge cases: an explicit ROWS frame, so
--     same-date rows are never peers; the last margin skips votes without a tally (IGNORE NULLS).
vote_cum AS (
    SELECT bill_key, event_date,
        last_value(last_margin IGNORE NULLS) OVER w AS last_margin,
        min(min_margin) OVER w AS min_margin_cum,
        sum(n_close)    OVER w AS n_close_cum,
        sum(n_floor)    OVER w AS n_floor_cum
    FROM vote_day
    WINDOW w AS (PARTITION BY bill_key ORDER BY event_date
                 ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
),

-- [6] What: per (bill, entry date), the last committee stay entered that day.
--     | Why: the bill's current committee on d is the most recent stay entered on or before d,
--       if it is still open (checked in [12]). | Edge cases: a bill reported and rereferred
--       on the same day is in the second committee; exit_date and stage_deadline are used
--       only as "has not happened by d" tests.
stay_day AS (
    SELECT bill_key, entry_date,
        -- arg_max_null, not arg_max: arg_max skips a NULL value, so an open stay (exit_date
        -- NULL) entered on the same day as a closed one would borrow the closed stay's exit.
        -- The as-of replay test found this; it only bites live, where stays are still open.
        arg_max_null(committee_family_key, entry_seq) AS committee_family_key,
        arg_max_null(is_money_committee, entry_seq)   AS is_money_committee,
        arg_max_null(exit_date, entry_seq)            AS exit_date,
        arg_max_null(stage_deadline, entry_seq)       AS stage_deadline,
        max(entry_seq)                           AS entry_seq
    FROM {{ ref('fact_committee_stay') }}
    WHERE bill_key IN (SELECT bill_key FROM {{ ref('spine_bill_day') }})
    GROUP BY bill_key, entry_date
),

-- [7] What: the first date the bill was rereferred to a money committee.
--     | Why: "ever rereferred by d" is first_date <= d, which needs no later information.
--     | Edge cases: only a stay that is not the bill's first in that chamber is a rereferral,
--       so a first referral to a money committee (a tax bill to Finance, or a House bill's
--       first Senate referral to Finance and Appropriations) does not count. The rank uses
--       only earlier entries.
money_rereferral AS (
    SELECT bill_key, min(entry_date) AS first_money_rereferral_date
    FROM (SELECT bill_key, entry_date, is_money_committee,
                 row_number() OVER (PARTITION BY bill_key, committee_chamber ORDER BY entry_seq
                                    ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS n_in_chamber
          FROM {{ ref('fact_committee_stay') }})
    WHERE is_money_committee AND n_in_chamber > 1
    GROUP BY bill_key
),

-- [8] What: per (bill, date), the last subcommittee recommendation of the day.
--     | Why: subcommittee_recommendation is the latest one in the current committee stay.
--     | Edge cases: "recommends referring to" (LegiScan and legacy wording; the blob writes
--       "reporting and referring") counts as report, so the categories mean the same in every
--       era; strike, incorporate and "failed to recommend" are 'other'.
subcomm_day AS (
    SELECT bill_key, event_date,
        arg_max(CASE
            WHEN event_type IN ('subcommittee_report', 'subcommittee_report_amended',
                                'subcommittee_refer')       THEN 'report'
            WHEN event_type = 'subcommittee_table'          THEN 'table'
            WHEN event_type = 'subcommittee_pbi'            THEN 'pbi'
            WHEN event_type = 'subcommittee_continue'       THEN 'continue'
            ELSE 'other' END, event_seq)                                       AS recommendation,
        max(event_seq)                                                         AS rec_seq
    FROM {{ ref('fact_bill_event') }}
    WHERE event_type IN ('subcommittee_report', 'subcommittee_report_amended',
                         'subcommittee_refer', 'subcommittee_table', 'subcommittee_pbi',
                         'subcommittee_continue', 'subcommittee_strike',
                         'subcommittee_incorporate', 'subcommittee_failed')
      AND bill_key IN (SELECT bill_key FROM {{ ref('spine_bill_day') }})
    GROUP BY bill_key, event_date
),

-- [9] What: open bills per committee per day: +1 on entry, -1 on the first day a stay is
--     no longer open (its exit date, or the day after its scheduled deadline).
--     | Why: committee_backlog_as_of_d. Each stay is open on [entry_date, close_date), which is
--       exactly the "still open at d" rule of [12], so it needs nothing after d.
--     | Edge cases: in-scope bills of the same session, carryovers included, so choosing the
--       bills needs no label (their earlier-year stays closed at "Continued", so they add
--       little); a stay entered after its deadline (special sessions) never opens.
backlog_delta AS (
    SELECT session_code, committee_family_key, entry_date AS delta_date, 1 AS delta
    FROM (SELECT s.session_code, s.committee_family_key, s.entry_date,
                 least(coalesce(s.exit_date, s.stage_deadline + 1), s.stage_deadline + 1) AS close_date
          FROM {{ ref('fact_committee_stay') }} AS s
          JOIN {{ ref('dim_bill') }} AS b ON b.bill_key = s.bill_key
          WHERE b.is_in_scope)
    WHERE close_date > entry_date
    UNION ALL
    SELECT session_code, committee_family_key, close_date, -1
    FROM (SELECT s.session_code, s.committee_family_key, s.entry_date,
                 least(coalesce(s.exit_date, s.stage_deadline + 1), s.stage_deadline + 1) AS close_date
          FROM {{ ref('fact_committee_stay') }} AS s
          JOIN {{ ref('dim_bill') }} AS b ON b.bill_key = s.bill_key
          WHERE b.is_in_scope)
    WHERE close_date > entry_date
),

-- [9b] What: open stays per committee per day: a running sum of the +1/-1 changes.
--     | Why: committee_backlog_as_of_d is its value on the latest change date on or before d
--       (ASOF join). | Edge cases: same-day changes are summed first, so each date has one row,
--       which the ASOF join needs.
backlog_cum AS (
    SELECT session_code, committee_family_key, delta_date,
        sum(day_delta) OVER (PARTITION BY session_code, committee_family_key ORDER BY delta_date
                             ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS n_open
    FROM (SELECT session_code, committee_family_key, delta_date, sum(delta) AS day_delta
          FROM backlog_delta
          GROUP BY session_code, committee_family_key, delta_date)
),

-- [10] What: the patron's party in the session, and their bills filed by each date.
--     | Why: party and majority status (D-25, D-07); the majority is judged in the bill's
--       chamber of origin, the chamber the patron filed in, which is known at filing
--       (dim_member.chamber is the session's last value: 2023 Bagby moved chambers mid-session).
--       patron_bills_this_session counts the
--       patron's in-scope bills of this session that exist on d. | Edge cases: the filing chief
--       patron is used (D-42), so a successor patron never changes a bill's history. A carryover
--       counts from day 0, when it becomes this session's bill, alive or not: deciding which
--       carryovers to count by their later fate would read a label (D-46).
patron AS (
    SELECT m.session_code, m.person_key, m.party
    FROM {{ ref('dim_member') }} AS m
),

-- [10b] What: per patron and session, how many of their bills existed by each date.
--     | Why: patron_bills_this_session on d is the value on the latest date on or before d.
--       | Edge cases: carryovers count from day 0 (see [10]); bills with the same first date are
--       counted together, so each date has one row.
patron_bill_cum AS (
    SELECT session_code, person_key, first_seen_date,
        sum(n) OVER (PARTITION BY session_code, person_key ORDER BY first_seen_date
                     ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS n_bills_cum
    FROM (SELECT b.session_code, b.chief_patron_id AS person_key,
                 CASE WHEN b.is_carryover THEN ds.day_1 - 1
                      ELSE least(coalesce(b.introduction_date, b.first_event_date),
                                 coalesce(b.first_event_date, b.introduction_date))
                 END AS first_seen_date,
                 count(*) AS n
          FROM {{ ref('dim_bill') }} AS b
          JOIN {{ ref('dim_session') }} AS ds ON ds.session_code = b.session_code
          WHERE b.is_in_scope
          GROUP BY ALL)
),

-- [11] What: prior-session rates with empirical-Bayes shrinkage, over a fixed window.
--     | Why: a patron's or committee's record predicts the bill, but a member with three
--       earlier bills has a noisy rate. Shrinking pulls it toward a parent mean:
--       (successes + m * parent) / (n + m), with prior strength m = 10 bills for patrons (about
--       half a member's yearly bills) and m = 20 referrals for committees. The window is the
--       K = 2 allowed sessions just before the row's session (one odd and one even year), and
--       the rate is NULL unless both exist: with "every earlier session" the counts would grow
--       with the length of the data and act as a session counter (leakage audit, D-46).
--     | Edge cases: only sessions strictly before the row's session and allowed by the gate;
--       the patron follows person_key across sources (D-25); the patron parent mean is over
--       window bills whose patron then had the same chamber and majority status as the row's
--       patron now; the committee parent is every committee of that chamber.
allowed_years AS (
    SELECT DISTINCT a.session_code, ds.session_year
    FROM allowed_sessions AS a
    JOIN {{ ref('dim_session') }} AS ds USING (session_code)
),

-- [11b] What: for each session with spine rows, its two most recent allowed earlier sessions.
--     | Why: the fixed K = 2 window of [11]. | Edge cases: ordered by session_year, newest
--       first; the first allowed sessions find fewer than two.
prior_window AS (
    SELECT c.session_code, a.session_code AS prior_session_code
    FROM (SELECT DISTINCT session_code, session_year FROM sp) AS c
    JOIN allowed_years AS a ON a.session_year < c.session_year
    QUALIFY row_number() OVER (PARTITION BY c.session_code ORDER BY a.session_year DESC
                               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) <= 2
),

-- [11c] What: only the complete windows (both earlier sessions exist).
--     | Why: a rate from one session would mix a shorter history into the same feature, so it
--       is NULL instead. | Edge cases: the first two allowed sessions have none.
full_window AS (
    SELECT session_code, prior_session_code
    FROM prior_window
    WHERE session_code IN (SELECT session_code FROM prior_window
                           GROUP BY session_code HAVING count(*) = 2)
),

-- [11d] What: every resolved in-scope bill with its patron, chamber of origin, whether the
--     patron was then in the majority, and whether it was enacted. | Why: the inputs of the
--     patron rates; the window join below keeps earlier sessions only. | Edge cases: carryovers
--     are left out (their bill belongs to the year it was filed); open bills never count.
prior_bills AS (
    SELECT b.session_code, b.chief_patron_id AS person_key, b.chamber_of_origin AS chamber,
           m.party = CASE b.chamber_of_origin WHEN 'H' THEN ds.house_majority
                                              WHEN 'S' THEN ds.senate_majority END AS was_majority,
           o.enacted
    FROM {{ ref('dim_bill') }} AS b
    JOIN {{ ref('label_bill_outcome') }} AS o ON o.bill_key = b.bill_key
    JOIN {{ ref('dim_session') }} AS ds ON ds.session_code = b.session_code
    JOIN patron AS m ON m.session_code = b.session_code AND m.person_key = b.chief_patron_id
    WHERE b.is_in_scope AND NOT b.is_carryover AND o.terminal_class <> 'open'
),

-- [11e] What: each chief patron of a spine bill with the chamber of origin and majority status
--     in this session. | Why: chooses the parent pool (same chamber, same majority status).
--     | Edge cases: a patron who filed in both chambers appears once per chamber (2026 Jones).
cur_patrons AS (
    SELECT DISTINCT sp.session_code, sp.chief_patron_id AS person_key,
           sp.chamber_of_origin AS chamber,
           p.party = CASE sp.chamber_of_origin WHEN 'H' THEN sp.house_majority
                                               WHEN 'S' THEN sp.senate_majority END AS is_majority
    FROM sp
    JOIN patron AS p ON p.session_code = sp.session_code AND p.person_key = sp.chief_patron_id
),

-- [11f] What: the window's enactment rate by chamber and majority status. | Why: the parent mean
--     that the shrinkage pulls toward. | Edge cases: none for an incomplete window.
patron_parent AS (
    SELECT w.session_code, pb.chamber, pb.was_majority, avg(pb.enacted) AS parent_rate
    FROM full_window AS w
    JOIN prior_bills AS pb ON pb.session_code = w.prior_session_code
    GROUP BY w.session_code, pb.chamber, pb.was_majority
),

-- [11g] What: each patron's own bills (n) and enactments (k) in the window. | Why: the data part
--     of the shrunk rate. | Edge cases: a member new to the legislature has no row; n = k = 0
--     below, so their rate is the parent mean.
patron_own AS (
    SELECT w.session_code, pb.person_key, count(*) AS n_prior, sum(pb.enacted) AS k_prior
    FROM full_window AS w
    JOIN prior_bills AS pb ON pb.session_code = w.prior_session_code
    GROUP BY w.session_code, pb.person_key
),

-- [11h] What: parent mean, n and k together per (session, patron, chamber). | Why: one join in
--     the final select. | Edge cases: the inner join to the parent drops sessions without a
--     complete window, so the feature is NULL there.
patron_prior AS (
    SELECT c.session_code, c.person_key, c.chamber, pp.parent_rate,
           coalesce(po.n_prior, 0) AS n_prior, coalesce(po.k_prior, 0) AS k_prior
    FROM cur_patrons AS c
    JOIN patron_parent AS pp
      ON pp.session_code = c.session_code AND pp.chamber = c.chamber
     AND pp.was_majority = c.is_majority
    LEFT JOIN patron_own AS po
      ON po.session_code = c.session_code AND po.person_key = c.person_key
),

-- [11i] What: each committee fate of a resolved bill. | Why: the inputs of the committee rates;
--     the window join below keeps earlier sessions only. | Edge cases: reads a label table, which
--     is safe only because of that window.
committee_fates AS (
    SELECT f.session_code, f.committee_family_key, left(f.committee_family_key, 1) AS chamber,
           f.is_killed, f.is_no_vote_death
    FROM {{ ref('label_committee_fate') }} AS f
    JOIN {{ ref('label_bill_outcome') }} AS o ON o.bill_key = f.bill_key
    WHERE o.terminal_class <> 'open'
),

-- [11j] What: the window's kill and no-vote death rates by chamber. | Why: the parent means.
--     | Edge cases: the chamber is the first letter of the committee family key.
committee_parent AS (
    SELECT w.session_code, f.chamber,
           avg(f.is_killed::INTEGER) AS parent_kill,
           avg(f.is_no_vote_death::INTEGER) AS parent_no_vote
    FROM full_window AS w
    JOIN committee_fates AS f ON f.session_code = w.prior_session_code
    GROUP BY w.session_code, f.chamber
),

-- [11k] What: each committee family's referrals, kills and no-vote deaths in the window.
--     | Why: the n and k of the shrunk rates. | Edge cases: a renamed committee counts as one
--       family (dim_committee_crosswalk).
committee_own AS (
    SELECT w.session_code, f.committee_family_key,
           count(*) AS n_prior,
           count(*) FILTER (WHERE f.is_killed) AS k_killed,
           count(*) FILTER (WHERE f.is_no_vote_death) AS k_no_vote
    FROM full_window AS w
    JOIN committee_fates AS f ON f.session_code = w.prior_session_code
    GROUP BY w.session_code, f.committee_family_key
),

-- [11l] What: every committee family of the chamber with its parent rates and own counts.
--     | Why: a family with no referrals in the window still gets the parent rate. | Edge cases:
--       missing counts become 0.
committee_prior AS (
    SELECT cp.session_code, k.committee_family_key, cp.parent_kill, cp.parent_no_vote,
           coalesce(co.n_prior, 0) AS n_prior, coalesce(co.k_killed, 0) AS k_killed,
           coalesce(co.k_no_vote, 0) AS k_no_vote
    FROM committee_parent AS cp
    JOIN (SELECT DISTINCT committee_family_key FROM {{ ref('dim_committee_crosswalk') }}) AS k
      ON left(k.committee_family_key, 1) = cp.chamber
    LEFT JOIN committee_own AS co
      ON co.session_code = cp.session_code AND co.committee_family_key = k.committee_family_key
),

-- [12] What: every as-of lookup joined to the spine.
--     | Why: ASOF LEFT JOIN takes, for each (bill, d), the latest row dated on or before d.
--       ev7 reads the running total as of d - 7 for the 7-day count.
--     | Edge cases: rows before a bill's first event get NULL running totals (coalesced to 0
--       below); "in committee" needs the stay unexited by d and d on or before its deadline.
joined AS (
    SELECT
        sp.*,
        ec.n_events_cum, ec.n_amend_cum, ec.n_substitute_cum, ec.stage, ec.stage_since,
        e7.n_events_cum                                                        AS n_events_cum_7d_ago,
        vc.last_margin, vc.min_margin_cum, vc.n_close_cum, vc.n_floor_cum,
        st.committee_family_key AS stay_committee, st.is_money_committee AS stay_is_money,
        st.entry_seq AS stay_entry_seq,
        (st.entry_date IS NOT NULL
         AND (st.exit_date IS NULL OR st.exit_date > sp.snapshot_date)
         AND sp.snapshot_date <= st.stage_deadline)                            AS is_in_committee,
        sc.recommendation, sc.rec_seq,
        mr.first_money_rereferral_date,
        p.party AS patron_party,
        pb.n_bills_cum
    FROM sp
    ASOF LEFT JOIN ev_cum AS ec
      ON ec.bill_key = sp.bill_key AND sp.snapshot_date >= ec.event_date
    ASOF LEFT JOIN ev_cum AS e7
      ON e7.bill_key = sp.bill_key AND sp.snapshot_date - 7 >= e7.event_date
    ASOF LEFT JOIN vote_cum AS vc
      ON vc.bill_key = sp.bill_key AND sp.snapshot_date >= vc.event_date
    ASOF LEFT JOIN stay_day AS st
      ON st.bill_key = sp.bill_key AND sp.snapshot_date >= st.entry_date
    ASOF LEFT JOIN subcomm_day AS sc
      ON sc.bill_key = sp.bill_key AND sp.snapshot_date >= sc.event_date
    LEFT JOIN money_rereferral AS mr ON mr.bill_key = sp.bill_key
    LEFT JOIN patron AS p ON p.session_code = sp.session_code AND p.person_key = sp.chief_patron_id
    ASOF LEFT JOIN patron_bill_cum AS pb
      ON pb.session_code = sp.session_code AND pb.person_key = sp.chief_patron_id
     AND sp.snapshot_date >= pb.first_seen_date
)

SELECT
    j.bill_key,
    j.session_code,
    j.snapshot_date,
    -- calendar and time (scheduled dates only)
    j.session_day,
    CAST(j.session_day AS DOUBLE) / j.scheduled_length_as_of                   AS frac_of_session,
    j.phase,
    CAST(datediff('day', j.snapshot_date, j.crossover_date) AS INTEGER)        AS days_to_crossover,
    CAST(datediff('day', j.snapshot_date, j.committee_deadline) AS INTEGER)    AS days_to_committee_deadline,
    CAST(datediff('day', j.snapshot_date, j.scheduled_adjournment_date) AS INTEGER)
                                                                               AS days_to_adjournment,
    j.scheduled_length_days < 60                                               AS is_short_session,
    j.can_continue_bills                                                       AS session_allows_continuation,
    j.is_prefiled,
    CAST(datediff('day', j.first_seen_date, j.snapshot_date) AS INTEGER)       AS days_since_introduction,
    j.chamber_of_origin = 'S'                                                  AS is_senate_bill,
    -- stage and momentum
    CAST(coalesce(j.stage, 0) AS INTEGER)                                      AS current_stage,
    CAST(datediff('day', coalesce(CASE WHEN coalesce(j.stage, 0) > 0 THEN j.stage_since END,
                                  j.first_seen_date), j.snapshot_date) AS INTEGER)
                                                                               AS days_in_stage,
    CAST(coalesce(j.n_events_cum, 0) AS INTEGER)                               AS total_events_to_date,
    CAST(coalesce(j.n_events_cum, 0) - coalesce(j.n_events_cum_7d_ago, 0) AS INTEGER)
                                                                               AS events_last_7d,
    CASE WHEN j.is_in_committee AND j.rec_seq > j.stay_entry_seq THEN j.recommendation
         ELSE 'none' END                                                       AS subcommittee_recommendation,
    coalesce(j.n_substitute_cum, 0) > 0                                        AS reported_with_substitute,
    CAST(coalesce(j.n_amend_cum, 0) AS INTEGER)                                AS amendment_count,
    coalesce(j.first_money_rereferral_date <= j.snapshot_date, FALSE)          AS rereferred_to_money_committee,
    coalesce(j.is_in_committee AND j.stay_is_money, FALSE)                     AS pending_in_money_committee,
    -- patron and politics
    j.patron_party,
    j.patron_party = CASE j.chamber_of_origin WHEN 'H' THEN j.house_majority
                                              WHEN 'S' THEN j.senate_majority END AS patron_is_majority,
    j.patron_party = j.governor_party                                          AS patron_matches_governor_party,
    j.is_unified_government                                                    AS unified_government,
    CASE WHEN pp.parent_rate IS NOT NULL
         THEN (pp.k_prior + 10 * pp.parent_rate) / (pp.n_prior + 10) END       AS patron_prior_pass_rate,
    CAST(coalesce(j.n_bills_cum, 0) AS INTEGER)                                AS patron_bills_this_session,
    -- committee (the committee holding the bill on d; NULL when it is not in committee)
    CASE WHEN j.is_in_committee THEN j.stay_committee END                      AS committee_family,
    CASE WHEN j.is_in_committee AND cp.parent_kill IS NOT NULL
         THEN (cp.k_killed + 20 * cp.parent_kill) / (cp.n_prior + 20) END      AS committee_prior_kill_rate,
    CASE WHEN j.is_in_committee AND cp.parent_no_vote IS NOT NULL
         THEN (cp.k_no_vote + 20 * cp.parent_no_vote) / (cp.n_prior + 20) END  AS committee_prior_no_vote_death_rate,
    CASE WHEN j.is_in_committee THEN CAST(bl.n_open AS INTEGER) END            AS committee_backlog_as_of_d,
    -- votes and friction (tallies from the action text, every source)
    j.last_margin                                                              AS last_vote_margin,
    j.min_margin_cum                                                           AS min_margin_to_date,
    CAST(coalesce(j.n_close_cum, 0) AS INTEGER)                                AS n_close_votes,
    CAST(coalesce(j.n_floor_cum, 0) AS INTEGER)                                AS floor_vote_count
{%- if var('inject_canary') %},
    -- CANARIES, test builds only (var inject_canary): deliberately leaky columns that
    -- tests/test_leakage.py injects to prove its comparisons can fail. The first reads the label
    -- (caught on day d); the second reads every later session (caught in the earlier-session
    -- rows: a replay holds no session after d's, so an earlier session's count drops).
    CAST(canary.resolution_date - j.snapshot_date AS INTEGER)                  AS days_until_resolution,
    CAST(coalesce(canary_later.n_bills, 0) AS INTEGER)                         AS patron_bills_later_sessions
{%- endif %}
FROM joined AS j
{%- if var('inject_canary') %}
LEFT JOIN {{ ref('label_bill_outcome') }} AS canary ON canary.bill_key = j.bill_key
LEFT JOIN (SELECT cur.session_year, nb.chief_patron_id, count(*) AS n_bills
           FROM {{ ref('dim_bill') }} AS nb
           JOIN {{ ref('dim_session') }} AS ns ON ns.session_code = nb.session_code
           JOIN (SELECT DISTINCT session_year FROM {{ ref('dim_session') }}) AS cur
             ON ns.session_year > cur.session_year
           GROUP BY ALL) AS canary_later
       ON canary_later.session_year = j.session_year
      AND canary_later.chief_patron_id = j.chief_patron_id
{%- endif %}
-- chamber too: a patron can file in both chambers in one session (D-42 filing patron)
LEFT JOIN patron_prior AS pp
  ON pp.session_code = j.session_code AND pp.person_key = j.chief_patron_id
 AND pp.chamber = j.chamber_of_origin
LEFT JOIN committee_prior AS cp
  ON cp.session_code = j.session_code AND cp.committee_family_key = j.stay_committee
ASOF LEFT JOIN backlog_cum AS bl
  ON bl.session_code = j.session_code AND bl.committee_family_key = j.stay_committee
 AND j.snapshot_date >= bl.delta_date
