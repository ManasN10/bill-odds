-- Assertions for fact_bill_version. Each block returns violating rows.
SELECT 'duplicate_key' AS check_name, bill_key || ' ' || version_kind || ' ' || doc_id AS detail
FROM {{ ref('fact_bill_version') }}
GROUP BY bill_key, version_kind, doc_id HAVING count(*) > 1

UNION ALL
-- Text versions are dated; summaries have a recognised stage.
SELECT 'text_without_date', bill_key || ' ' || doc_id
FROM {{ ref('fact_bill_version') }}
WHERE version_kind = 'text' AND version_date IS NULL

UNION ALL
SELECT 'summary_without_stage', bill_key || ' ' || doc_id || ' ' || coalesce(version_type, '')
FROM {{ ref('fact_bill_version') }}
WHERE version_kind = 'summary' AND version_stage IS NULL

UNION ALL
-- A version belongs to a known bill.
SELECT 'version_bill_unknown', v.bill_key
FROM {{ ref('fact_bill_version') }} AS v
LEFT JOIN {{ ref('dim_bill') }} AS b USING (bill_key)
WHERE b.bill_key IS NULL
{% if var('asof_date') %}
-- An as-of build holds only the sessions that had begun by asof_date (dim_session, dim_bill);
-- this file's rows of later sessions lie outside that world, so they are not checked here.
  AND split_part(v.bill_key, ':', 1) IN (SELECT session_code FROM {{ ref('dim_session') }})
{% endif %}
