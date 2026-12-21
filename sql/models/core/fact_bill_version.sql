-- Model:   fact_bill_version
-- Grain:   one row per bill text version or summary
-- Keys:    unique (bill_key, version_kind, doc_id)
-- Inputs:  bronze.bills (Full_text_doc1-6 and dates), bronze.summaries, bronze.legiscan_texts,
--          bronze.legiscan_bills
-- Leakage: a text version is dated (version_date) and usable as of that date. Summaries have
--          no date (version_date NULL). Only the version_stage = 'introduced' row may be read
--          as of a date: the mere existence of a passed or enacted summary reveals the outcome.
--          Version lists differ by era (LIS: up to six docs from the newest Bills.csv;
--          LegiScan: every version with its own type names), so version counts are not a
--          feature until mapped to one shared set and checked for parity (D-29).
--
-- Bill texts and summaries. LIS (2023-2027): the newest Bills.csv lists up to six text
-- versions with dates; Summaries.csv holds the summary of each stage as HTML. LegiScan
-- (2016-2022): text metadata only (type, date, doc id), no text and no summary (RECON).

-- [1] What: LIS text versions, unpivoted from the six doc/date column pairs.
--     | Why: the newest Bills.csv is the only LIS list of versions. | Edge cases: only the
--       newest fetch per session is read.
WITH lis_bills AS (
    SELECT * FROM {{ lis_bronze('bills') }}
    QUALIFY fetched_at_utc = max(fetched_at_utc) OVER (PARTITION BY session_code)
),
-- [1b] What: one row per (bill, text version) from the six doc/date pairs. | Why: LIS stores
--     versions as columns. | Edge cases: empty pairs are dropped.
lis_text AS (
    SELECT session_code, trim(bill_id) AS bill_number, trim(doc) AS doc_id, d AS version_date, n
    FROM lis_bills,
    LATERAL (VALUES (full_text_doc1, full_text_date1, 1), (full_text_doc2, full_text_date2, 2),
                    (full_text_doc3, full_text_date3, 3), (full_text_doc4, full_text_date4, 4),
                    (full_text_doc5, full_text_date5, 5), (full_text_doc6, full_text_date6, 6))
        AS t(doc, d, n)
    WHERE trim(coalesce(doc, '')) <> ''
),

-- [2] What: LIS summaries with the stage and the bold catchline.
--     | Why: the introduced catchline is the bill's introduced title (dim_bill).
--     | Edge cases: bill numbers are zero-padded ("HB0001"); type labels changed in 2025
--       ("Introduced" became "SUMMARY AS INTRODUCED").
lis_summary AS (
    SELECT
        session_code,
        regexp_replace(trim(sum_bilno), '^(HB|SB)0*', '\1')        AS bill_number,
        trim(summary_docid)                                        AS doc_id,
        CASE
            WHEN upper(summary_type) LIKE '%INTRODUCED%' THEN 'introduced'
            WHEN upper(summary_type) LIKE '%PASSED HOUSE OF ORIGIN%' THEN 'passed_origin'
            WHEN upper(summary_type) LIKE '%PASSED HOUSE%' THEN 'passed_house'
            WHEN upper(summary_type) LIKE '%PASSED SENATE%' THEN 'passed_senate'
            WHEN upper(summary_type) LIKE '%PASSED BOTH%' OR upper(summary_type) = 'SUMMARY AS PASSED'
                THEN 'passed'
            WHEN upper(summary_type) LIKE '%GOVERNOR%' THEN 'enacted_with_governor_recommendation'
            WHEN upper(summary_type) LIKE '%ENACTED%' THEN 'enacted'
        END                                                        AS version_stage,
        trim(summary_type)                                         AS version_type,
        nullif(trim(regexp_replace(regexp_replace(
            regexp_extract(summary_text, '(?is)<b>(.*?)</b>', 1), '<[^>]+>', '', 'g'), '\s+', ' ', 'g')), '')
                                                                   AS catchline,
        trim(regexp_replace(regexp_replace(summary_text, '<[^>]+>', ' ', 'g'), '\s+', ' ', 'g'))
                                                                   AS summary_plain
    FROM {{ lis_bronze('summaries') }}
    QUALIFY fetched_at_utc = max(fetched_at_utc) OVER (PARTITION BY session_code)
),

-- [3] What: LegiScan text versions (2016-2022). | Edge cases: 20212 folds into 20211 (D-35).
legiscan_text AS (
    SELECT
        CASE t.session_code WHEN '20212' THEN '20211' ELSE t.session_code END AS session_code,
        trim(t.bill_number)                                        AS bill_number,
        CAST(t.doc_id AS VARCHAR)                                  AS doc_id,
        CAST(t.date AS DATE)                                       AS version_date,
        trim(t.type)                                               AS version_type,
        CAST(t.list_position AS INTEGER)                           AS n
    FROM {{ source('bronze', 'legiscan_texts') }} AS t
    WHERE t.session_code IN {{ legiscan_bill_sessions() }}
    QUALIFY t.fetched_at_utc = max(t.fetched_at_utc) OVER (PARTITION BY t.session_code)
),

-- [4] What: LIS texts, LIS summaries and LegiScan texts in one shape. | Why: one table per
--     concept, whatever the source. | Edge cases: LegiScan has no summary, so those columns are
--     NULL for 2016-2022 (why content features are excluded, D-29).
stacked AS (
    SELECT session_code, bill_number, 'text' AS version_kind, doc_id, version_date,
           CAST(NULL AS VARCHAR) AS version_type, CAST(NULL AS VARCHAR) AS version_stage, n,
           CAST(NULL AS VARCHAR) AS catchline, CAST(NULL AS VARCHAR) AS summary_plain,
           'lis_bills' AS source
    FROM lis_text
    UNION ALL
    SELECT session_code, bill_number, 'summary', doc_id, CAST(NULL AS DATE), version_type,
           version_stage, CAST(NULL AS INTEGER), catchline, summary_plain, 'lis_summaries'
    FROM lis_summary
    -- the legacy 2023 file also holds summaries of 93 2022 bills that 2023 Bills.csv does not
    -- list; a summary counts only for a bill of the same session's Bills.csv
    WHERE (session_code, bill_number) IN (SELECT session_code, trim(bill_id) FROM lis_bills)
    UNION ALL
    SELECT session_code, bill_number, 'text', doc_id, version_date, version_type,
           CASE lower(version_type) WHEN 'prefiled' THEN 'introduced'
                WHEN 'introduced' THEN 'introduced' END, n, NULL, NULL, 'legiscan_texts'
    FROM legiscan_text
)

-- [5] What: in-scope bill numbers only, one row per key. | Why: the warehouse keys versions
--     by bill_key. | Edge cases: a 20211/20212 doc listed twice keeps its first position.
SELECT
    session_code || ':' || bill_number                             AS bill_key,
    session_code,
    bill_number,
    version_kind,
    doc_id,
    version_date,
    version_type,
    version_stage,
    n                                                              AS list_position,
    catchline,
    summary_plain,
    source
FROM stacked
WHERE regexp_matches(bill_number, '^(HB|SB)[1-9][0-9]*$')
QUALIFY row_number() OVER (PARTITION BY session_code, bill_number, version_kind, doc_id
                           ORDER BY n NULLS LAST, version_date NULLS LAST
                           ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
