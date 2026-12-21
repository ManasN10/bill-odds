-- Model:   fact_docket
-- Grain:   one row per (bill, committee, subcommittee, meeting date) on a LIS docket
-- Keys:    unique (bill_key, committee_id, subcommittee_no, meeting_date)
-- Inputs:  bronze.docket, bronze.subdocket, dim_committee_crosswalk
-- Leakage: a docket is published before the meeting, but bronze only knows when we fetched
--          it: first_seen_utc. As-of use must filter first_seen_utc <= the snapshot time, which
--          makes historical dockets (fetched after the session) unusable as features; only the
--          hourly 2027 archive gives true as-of dockets (D-29: likely fails the every-source rule).
--          last_seen_utc looks ahead of any earlier snapshot: as of time t a listing counts only
--          if it is in the version current at t; never compare last_seen_utc with anything but t.
--
-- Committee meeting agendas from LIS Docket.csv (committees) and Subdocket.csv
-- (subcommittees). RECON: the legacy files (2023-2024) are empty and the blob files list Senate
-- committees only; House hearings appear only as "Placed on ... Agenda" History events.

-- [1] What: every docket row from every stored version, with the first time we saw it.
--     | Why: live dockets change hourly; the first sighting is the as-of time.
--       | Edge cases: a closed session has one version, so first_seen_utc is its fetch time.
WITH rows_all AS (
    SELECT session_code, trim(bill_no) AS bill_number, trim(com_no) AS committee_id,
           CAST(NULL AS VARCHAR) AS subcommittee_no, doc_date AS meeting_date,
           trim(doc_no) AS docket_no, 'docket' AS docket_kind, fetched_at_utc
    FROM {{ lis_bronze('docket') }}
    UNION ALL
    SELECT session_code, trim(bill_no), trim(com_no), trim(sub_no), doc_date,
           CAST(NULL AS VARCHAR), 'subdocket', fetched_at_utc
    FROM {{ lis_bronze('subdocket') }}
)

-- [2] What: one row per bill, committee, subcommittee and date. | Edge cases: a bill listed
--     on two dockets the same day (rare) keeps the lowest docket number.
SELECT
    r.session_code || ':' || r.bill_number                         AS bill_key,
    r.session_code,
    r.bill_number,
    r.committee_id,
    r.subcommittee_no,
    x.committee_family_key,
    r.meeting_date,
    r.docket_kind,
    min(r.docket_no)                                               AS docket_no,
    min(r.fetched_at_utc)                                          AS first_seen_utc,
    max(r.fetched_at_utc)                                          AS last_seen_utc
FROM rows_all AS r
LEFT JOIN {{ ref('dim_committee_crosswalk') }} AS x ON x.lis_committee_id = r.committee_id
WHERE regexp_matches(r.bill_number, '^(HB|SB)[1-9][0-9]*$')
GROUP BY ALL
