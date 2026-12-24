-- Model:   fact_patron
-- Grain:   one row per (bill, person, patron role)
-- Keys:    unique (bill_key, person_key, patron_role)
-- Inputs:  bronze.sponsors and bronze.bills (LIS, 2023-2027), bronze.legiscan_sponsors and
--          legiscan_bills (2016-2022), dim_member, dim_member_crosswalk
-- Leakage: patron_chamber is LegiScan's chamber for the session, not the chamber at filing
--          (differs only for members who moved chambers mid-session).
--          as_of_class follows RECON's as-of table. 'static-at-introduction': the chief patron
--          is fixed when the bill is filed, safe as of any date. 'current-only': co-patrons can
--          be added or removed during session, so these lists are the final state; as features
--          they leak (invariant 1) until hourly Sponsors snapshots make them dated.
--
-- Patrons per bill with their party in that session. One source per session, the same one the
-- event log uses: LegiScan for 2016-2022, LIS Sponsors from 2023 (D-35).
--   LIS PATRON_TYPE "n - <role>": Chief Patron, Chief Co-Patron, Co-Patron, Incorporated Chief
--     Co-Patron (patron of a bill incorporated into this one), Offered (2025 on). A chief
--     patron Sponsors has dropped comes from Bills.csv; a second chief patron is a successor.
--   LegiScan: sponsor_order 1 is the chief patron; other sponsor_type_id 1 rows are chief
--     co-patrons; sponsor_type_id 2 rows are co-patrons.

-- [1] What: LIS sponsors, newest version per session, mapped to the person key.
--     | Why: the crosswalk gives one person key across eras (D-25). | Edge cases: a member can
--       hold two roles on a bill ("Chief Patron" and "Offered"); both rows stay.
WITH lis AS (
    SELECT
        s.session_code,
        -- legacy Sponsors zero-pads bill numbers ("HB0053")
        s.session_code || ':' || regexp_replace(trim(s.bill_number), '^([A-Z]{2})0*', '\1')
                                                                   AS bill_key,
        trim(s.member_id)                                          AS member_id,
        coalesce(CAST(x.people_id AS VARCHAR), 'lis:' || x.member_id) AS person_key,
        CASE lower(trim(regexp_replace(s.patron_type, '^[0-9]+\s*-\s*', '')))
            WHEN 'chief patron' THEN 'chief_patron'
            WHEN 'chief co-patron' THEN 'chief_co_patron'
            WHEN 'co-patron' THEN 'co_patron'
            WHEN 'incorporated chief co-patron' THEN 'incorporated_chief_co_patron'
            WHEN 'offered' THEN 'offered'
        END                                                        AS patron_role,
        TRY_CAST(regexp_extract(s.patron_type, '^([0-9]+)', 1) AS INTEGER) AS patron_order,
        'lis_sponsors'                                             AS source
    FROM {{ lis_bronze('sponsors') }} AS s
    LEFT JOIN {{ ref('dim_member_crosswalk') }} AS x ON x.member_id = trim(s.member_id)
    -- the newest version, or in an as-of build the newest fetched by the end of the day (D-66)
    QUALIFY {{ undated_version_filter('s.fetched_at_utc', 's.session_code',
                                      asof_partition='s.session_code, trim(s.bill_number)') }}
),

-- [2] What: LegiScan sponsors. | Why: the only patron list for 2016-2022. | Edge cases: 20212
--     rows file under 20211 (D-35) and duplicate 20211 rows are collapsed in [3].
legiscan AS (
    SELECT
        CASE s.session_code WHEN '20212' THEN '20211' WHEN '20222' THEN '20221'
                            ELSE s.session_code END                AS session_code,
        CASE s.session_code WHEN '20212' THEN '20211' WHEN '20222' THEN '20221'
                            ELSE s.session_code END || ':' || trim(b.bill_number) AS bill_key,
        CAST(NULL AS VARCHAR)                                      AS member_id,
        CAST(s.people_id AS VARCHAR)                               AS person_key,
        CASE WHEN CAST(s.sponsor_order AS INTEGER) = 1 THEN 'chief_patron'
             WHEN CAST(s.sponsor_type_id AS INTEGER) = 1 THEN 'chief_co_patron'
             ELSE 'co_patron' END                                  AS patron_role,
        CAST(s.sponsor_order AS INTEGER)                           AS patron_order,
        'legiscan_sponsors'                                        AS source
    FROM {{ source('bronze', 'legiscan_sponsors') }} AS s
    JOIN {{ source('bronze', 'legiscan_bills') }} AS b
      ON b.bill_id = s.bill_id AND b.session_code = s.session_code
    QUALIFY s.fetched_at_utc = max(s.fetched_at_utc) OVER (PARTITION BY s.session_code)
        AND b.fetched_at_utc = max(b.fetched_at_utc) OVER (PARTITION BY b.session_code)
),

-- [3] What: chief patrons Sponsors no longer lists, from Bills.csv Patron_id.
--     | Is Patron_id the filing patron or the current one? On all 58 bills of 2023-2025 that
--       have a successor chief patron, Patron_id names the filing patron, never the successor,
--       so these rows keep 'static-at-introduction' (checked 2026-12-18; D-42).
--     | Why: when a member leaves the chamber (Srinivasan and Bennett-Parker moved to the
--       Senate), LIS Sponsors drops them from their House bills, but Bills.csv keeps the
--       chief patron. | Edge cases: legacy ids are unpadded ("H173").
lis_bills AS (
    SELECT session_code, session_code || ':' || trim(bill_id) AS bill_key,
           CASE WHEN regexp_matches(trim(patron_id), '^[HS][0-9]+$')
                THEN left(trim(patron_id), 1) || lpad(substr(trim(patron_id), 2), 4, '0') END
                                                                   AS member_id
    FROM {{ lis_bronze('bills') }}
    -- D-66, as in [1]
    QUALIFY {{ undated_version_filter('fetched_at_utc',
                                      asof_partition='session_code, trim(bill_id)') }}
),
-- [3b] What: those Bills.csv chief patrons as patron rows, for bills Sponsors.csv has no
--     chief patron for. | Why: see [3]. | Edge cases: patron_order 0 sorts them first.
lis_bills_chief AS (
    SELECT b.session_code, b.bill_key, b.member_id,
           coalesce(CAST(x.people_id AS VARCHAR), 'lis:' || x.member_id) AS person_key,
           'chief_patron' AS patron_role, 0 AS patron_order, 'lis_bills' AS source
    FROM lis_bills AS b
    LEFT JOIN {{ ref('dim_member_crosswalk') }} AS x USING (member_id)
    WHERE b.member_id IS NOT NULL
      AND b.bill_key NOT IN (SELECT bill_key FROM lis WHERE patron_role = 'chief_patron')
),

-- [4] What: one source per session, then one row per key.
--     | Why: 2023-2024 bills appear in both sources; one method per era (D-29): LIS wherever
--       LIS Bills.csv exists for the session, LegiScan before. | Edge cases: lowest
--       patron_order wins a duplicate.
chosen AS (
    SELECT p.*
    FROM (SELECT * FROM lis UNION ALL SELECT * FROM lis_bills_chief
          UNION ALL SELECT * FROM legiscan) AS p
    WHERE (p.session_code IN (SELECT DISTINCT session_code FROM lis_bills))
          = (p.source IN ('lis_sponsors', 'lis_bills'))
    QUALIFY row_number() OVER (PARTITION BY p.bill_key, p.person_key, p.patron_role
                               ORDER BY p.patron_order, p.session_code
                               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
),

-- [5] What: one chief patron per bill: the lowest order; later ones are successors.
--     | Why: a chief patron who leaves mid-session hands bills on (2023: McClellan 1001, then
--       Hashmi 1002 on SB1322); the patron at filing is the as-of value, the successor is
--       current-state. | Edge cases: ties break on person_key.
ranked AS (
    SELECT * REPLACE (
        CASE WHEN patron_role = 'chief_patron'
              AND row_number() OVER (PARTITION BY bill_key, patron_role
                                     ORDER BY patron_order, session_code, person_key
                                     ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) > 1
             THEN 'successor_chief_patron' ELSE patron_role END AS patron_role)
    FROM chosen
)

SELECT
    c.bill_key,
    c.session_code,
    split_part(c.bill_key, ':', 2)                                 AS bill_number,
    c.person_key,
    c.member_id,
    m.people_id,
    c.patron_role,
    c.patron_order,
    m.party,
    m.chamber                                                      AS patron_chamber,
    CASE WHEN c.patron_role = 'chief_patron' THEN 'static-at-introduction'
         ELSE 'current-only' END                                   AS as_of_class,
    c.source
FROM ranked AS c
LEFT JOIN {{ ref('dim_member') }} AS m
  ON m.session_code = c.session_code AND m.person_key = c.person_key
