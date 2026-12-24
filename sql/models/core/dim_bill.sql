-- Model:   dim_bill
-- Grain:   one row per bill number per session (2021 Special Session I folded into 20211)
-- Keys:    unique (bill_key)
-- Inputs:  bronze.bills, bronze.legiscan_bills, bronze.legiscan_sponsors, fact_bill_event,
--          fact_bill_version, fact_patron, dim_session, config.excluded_bills
-- Leakage: title_current is current-state (invariant 1): it decides scope only. Label-only or
--          forbidden as features: title_current; companion_group_id (built from current
--          titles, for evaluation clustering only, D-42); chief_patron_lis_id,
--          chief_patron_people_id, chief_patron_name (from the newest Bills.csv or final
--          LegiScan dataset: current-state, and a successor can replace the filing patron);
--          in an as-of build every LIS field here comes from the newest Bills.csv fetched by
--          the end of the as-of day that lists the bill, Eastern (D-66, D-67, macro
--          undated_version_filter);
--          first_event_date and first_event_type (for the live session they move when History
--          backfills); source (identifies the era, D-29). Known on the filing date and safe:
--          introduction_date, is_prefiled, is_carryover, chief_patron_id (the filing chief
--          patron, fact_patron as_of_class 'static-at-introduction'). introduced_title is
--          point-in-time safe within LIS but NULL for 2016-2022, so it fails D-29 and is not a
--          v1.0 feature input; live, its first-seen time is not tracked yet.
--
-- Every bill the sources list, with its scope decision (invariant 3) and filing facts.

-- [1] What: LIS bills (2023-2027), newest Bills.csv version per session.
--     | Why: one row per bill; the live session stacks hourly versions. | Edge cases: legacy
--       patron ids are unpadded ("H173"); they are padded to the "H0173" form used elsewhere.
WITH lis_bills AS (
    SELECT
        session_code,
        trim(bill_id)                                              AS bill_number,
        trim(bill_description)                                     AS title_current,
        introduction_date,
        CASE WHEN regexp_matches(trim(patron_id), '^[HS][0-9]+$')
             THEN left(trim(patron_id), 1) || lpad(substr(trim(patron_id), 2), 4, '0')
        END                                                        AS chief_patron_lis_id,
        trim(patron_name)                                          AS chief_patron_name,
        'lis'                                                      AS source
    FROM {{ lis_bronze('bills') }}
    -- the newest version, or in an as-of build the newest fetched by the end of the day (D-66)
    QUALIFY {{ undated_version_filter('fetched_at_utc',
                                      asof_partition='session_code, trim(bill_id)') }}
),

-- [2] What: LegiScan bills (2016-2022); 20212 rows are filed under 20211.
--     | Why: the 2021 regular session and Special Session I are one session (D-35).
--       | Edge cases: a bill in both keeps its 20211 row; HB5001-HB5002 exist only in 20212.
--       20222 is not a regular session; its 47 continued bills are rows of 20221 already.
legiscan_bills AS (
    SELECT
        CASE session_code WHEN '20212' THEN '20211' ELSE session_code END AS session_code,
        trim(bill_number)                                          AS bill_number,
        trim(title)                                                AS title_current,
        CAST(NULL AS DATE)                                         AS introduction_date,
        CAST(NULL AS VARCHAR)                                      AS chief_patron_lis_id,
        CAST(NULL AS VARCHAR)                                      AS chief_patron_name,
        'legiscan'                                                 AS source,
        CAST(bill_id AS BIGINT)                                    AS legiscan_bill_id
    FROM {{ source('bronze', 'legiscan_bills') }}
    WHERE session_code IN {{ legiscan_bill_sessions() }}
    QUALIFY fetched_at_utc = max(fetched_at_utc) OVER (PARTITION BY session_code)
        AND row_number() OVER (
                PARTITION BY CASE session_code WHEN '20212' THEN '20211' ELSE session_code END,
                             trim(bill_number)
                ORDER BY session_code
                ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
),

-- [3] What: LegiScan's chief patron (sponsor_order 1) per bill.
--     | Why: LegiScan people_id is the person key across sources (D-25). | Edge cases: ties
--       on sponsor_order break on people_id so the choice is deterministic.
legiscan_chief AS (
    SELECT CAST(bill_id AS BIGINT) AS legiscan_bill_id,
           CAST(people_id AS BIGINT) AS chief_patron_people_id,
           trim(name)               AS chief_patron_name
    FROM {{ source('bronze', 'legiscan_sponsors') }}
    WHERE CAST(sponsor_order AS INTEGER) = 1
    QUALIFY row_number() OVER (PARTITION BY bill_id ORDER BY fetched_at_utc DESC, people_id
                               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
),

-- [3b] What: LIS and LegiScan bills in one shape, with LegiScan's chief patron attached.
--     | Why: everything after this treats both sources the same (D-29). | Edge cases: LegiScan
--       rows have no introduction date (filled from the first event below) and no LIS patron id.
all_bills AS (
    SELECT session_code, bill_number, title_current, introduction_date, chief_patron_lis_id,
           chief_patron_name, CAST(NULL AS BIGINT) AS chief_patron_people_id, source
    FROM lis_bills
    UNION ALL
    SELECT b.session_code, b.bill_number, b.title_current, b.introduction_date,
           b.chief_patron_lis_id, c.chief_patron_name, c.chief_patron_people_id, b.source
    FROM legiscan_bills AS b
    LEFT JOIN legiscan_chief AS c USING (legiscan_bill_id)
),

-- [4] What: each bill's first event and whether it was prefiled.
--     | Why: LegiScan has no introduction date; the first history row is the filing.
--       | Edge cases: a bill with no events (rare) keeps NULLs.
first_event AS (
    SELECT bill_key,
           min(event_date)                                          AS first_event_date,
           arg_min(event_type, event_seq)                           AS first_event_type
    FROM {{ ref('fact_bill_event') }}
    GROUP BY bill_key
),

-- [5] What: assemble, decide scope and the carryover flag.
--     | Why: invariant 3 (HB/SB only; no budget bills; carryovers flagged) and D-24
--       (carryover = in the odd-year record with an introduction date before July 1 of the
--       prior year; never the Carried_over flag). | Edge cases: budget bills are matched by
--       the exact title "Budget Bill." (2020 SB526, "Budget bill; broadband ...", is an
--       ordinary bill) and by the config list; both are checked by tests.
bills AS (
SELECT
    b.session_code || ':' || b.bill_number                         AS bill_key,
    b.session_code,
    s.session_year,
    b.bill_number,
    regexp_extract(b.bill_number, '^([A-Z]+)', 1)                  AS bill_type,
    left(b.bill_number, 1)                                         AS chamber_of_origin,
    b.title_current,
    coalesce(b.introduction_date, f.first_event_date)              AS introduction_date,
    f.first_event_date,
    coalesce(f.first_event_type = 'prefiled', FALSE)
        OR coalesce(coalesce(b.introduction_date, f.first_event_date) < s.day_1, FALSE)
                                                                   AS is_prefiled,
    (s.session_year % 2 = 1
        AND coalesce(b.introduction_date, f.first_event_date) < make_date(s.session_year - 1, 7, 1))
                                                                   AS is_carryover,
    CASE WHEN s.session_year % 2 = 1
          AND coalesce(b.introduction_date, f.first_event_date) < make_date(s.session_year - 1, 7, 1)
         THEN CAST(s.session_year - 1 AS VARCHAR) || '1' END       AS carryover_from_session_code,
    b.chief_patron_lis_id,
    b.chief_patron_people_id,
    b.chief_patron_name,
    CASE
        WHEN NOT regexp_matches(b.bill_number, '^(HB|SB)[1-9][0-9]*$') THEN 'resolution'
        WHEN b.title_current = 'Budget Bill.' THEN 'budget_bill'
        ELSE x.reason  -- budget_bill from the config list, or a written reason under "other"
    END                                                            AS excluded_reason,
    regexp_matches(b.bill_number, '^(HB|SB)[1-9][0-9]*$')
        AND b.title_current IS DISTINCT FROM 'Budget Bill.' AND x.bill_number IS NULL
                                                                   AS is_in_scope,
    b.source
FROM all_bills AS b
JOIN {{ ref('dim_session') }} AS s USING (session_code)
LEFT JOIN first_event AS f ON f.bill_key = b.session_code || ':' || b.bill_number
LEFT JOIN {{ source('config', 'excluded_bills') }} AS x
       ON x.session_code = b.session_code AND x.bill_number = b.bill_number
),

-- [6] What: the introduced title: the bold catchline of the introduced summary.
--     | Why: the current title changes as the bill is amended; the introduced one is known at
--       filing (invariant 1). | Edge cases: LIS only (2023-2027); LegiScan carries current
--       titles only (RECON), so 2016-2022 bills have NULL.
introduced AS (
    SELECT bill_key, min(catchline) AS introduced_title
    FROM {{ ref('fact_bill_version') }}
    WHERE version_kind = 'summary' AND version_stage = 'introduced'
    GROUP BY bill_key
),

-- [7] What: the chief patron at filing, as the person key (D-25).
--     | Why: one key across eras; a successor chief patron is not the filing patron.
--       | Edge cases: a patron without a crosswalk match stays NULL (a build test fails on it).
chief AS (
    SELECT bill_key, person_key AS chief_patron_id
    FROM {{ ref('fact_patron') }}
    WHERE patron_role = 'chief_patron'
),

-- [8] What: companion groups: in-scope HB and SB of one session whose current titles match
--     after lower-casing and dropping punctuation, when the group spans both chambers.
--     | Why: identical companions usually share a fate, so evaluation clusters them for
--       confidence intervals (D-42). Title is the one field every era has.
--     | Edge cases: the current title is current-state, so companion_group_id is for
--       evaluation only, never a feature. A title shared by several bills in one chamber
--       makes a larger group, which only widens the intervals.
titled AS (
    SELECT bill_key, session_code, chamber_of_origin,
           lower(trim(regexp_replace(title_current, '[^A-Za-z0-9]+', ' ', 'g'))) AS title_norm
    FROM bills
    WHERE is_in_scope AND title_current IS NOT NULL
),
-- [8b] What: each bill's companion group: the smallest bill key with the same normalized title.
--     | Why: a stable group id for clustering. | Edge cases: n_chambers keeps only groups that
--       span both chambers (a same-chamber duplicate is not a companion).
companion AS (
    SELECT bill_key,
           min(bill_key) OVER (PARTITION BY session_code, title_norm)     AS companion_group_id,
           count(DISTINCT chamber_of_origin) OVER (PARTITION BY session_code, title_norm)
                                                                          AS n_chambers
    FROM titled
)

SELECT
    b.bill_key, b.session_code, b.session_year, b.bill_number, b.bill_type, b.chamber_of_origin,
    i.introduced_title,
    b.title_current,
    b.introduction_date, b.first_event_date, b.is_prefiled, b.is_carryover,
    b.carryover_from_session_code,
    c.chief_patron_id,
    b.chief_patron_lis_id, b.chief_patron_people_id, b.chief_patron_name,
    b.excluded_reason, b.is_in_scope,
    CASE WHEN m.n_chambers = 2 THEN m.companion_group_id END        AS companion_group_id,
    b.source
FROM bills AS b
LEFT JOIN introduced AS i USING (bill_key)
LEFT JOIN chief AS c USING (bill_key)
LEFT JOIN companion AS m USING (bill_key)
