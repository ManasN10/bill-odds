{{ config(severity='warn') }}
-- Live-session actions no seed pattern matches: a warning, so a new LIS wording during session
-- is reviewed without stopping the hourly build. Fix by adding a reviewed seed row.
SELECT h.session_code, h.bill_key, h.action_text
FROM {{ ref('stg_history_unified') }} AS h
JOIN {{ ref('stg_action_match') }} AS m USING (marker, action_text)
JOIN {{ ref('dim_bill') }} AS b USING (bill_key)
WHERE m.event_type IS NULL
  AND b.is_in_scope
  AND h.session_code = (SELECT max(session_code) FROM {{ ref('dim_session') }})
