-- Assertions for stg_history_unified. In an as-of build (the live build, D-50), no provisional
-- event dated on or before the day History covers (history_cover_date, else asof_date) may
-- remain for a bill that History lists: History is complete through that day, so such an event
-- would be one no training row carries. Returns no rows in the training build (asof_date
-- null), where the per-bill rule applies instead.
{% if var('asof_date') %}
SELECT 'provisional event on or before the History cover date for a bill History lists' AS problem,
       u.bill_key || ' ' || u.event_date || ' ' || u.action_text AS detail
FROM {{ ref('stg_history_unified') }} AS u
WHERE u.is_provisional
  AND u.event_date <= DATE '{{ var("history_cover_date") or var("asof_date") }}'
  AND EXISTS (SELECT 1 FROM {{ ref('stg_lis_history') }} AS h
              WHERE h.session_code = u.session_code AND h.bill_number = u.bill_number)
{% else %}
SELECT 'none' AS problem, 'none' AS detail WHERE false
{% endif %}
