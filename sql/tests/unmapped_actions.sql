-- No in-scope action in a training session may be unclassified (a new wording must be added
-- to sql/seeds/action_patterns.csv, reviewed, before it can feed labels or features).
-- The live session is checked separately, as a warning (unmapped_actions_live).
SELECT h.session_code, h.bill_key, h.action_text
FROM {{ ref('stg_history_unified') }} AS h
JOIN {{ ref('stg_action_match') }} AS m USING (marker, action_text)
JOIN {{ ref('dim_bill') }} AS b USING (bill_key)
WHERE m.event_type IS NULL
  AND b.is_in_scope
  AND h.session_code <> (SELECT max(session_code) FROM {{ ref('dim_session') }})
