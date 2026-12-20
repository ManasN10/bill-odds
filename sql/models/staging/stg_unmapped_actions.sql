-- Model:   stg_unmapped_actions
-- Grain:   one row per (session_code, normalized action text) that no seed pattern matches
-- Keys:    unique (session_code, marker, normalized_text)
-- Inputs:  stg_history_unified, stg_action_match
-- Leakage: none
--
-- The worklist for extending sql/seeds/action_patterns.csv. The singular tests
-- unmapped_actions (training sessions, error) and unmapped_actions_live (2027, warn) read it.

-- [1] What: rows whose text matched nothing, counted per session with one example.
--     | Why: a reviewer adds a pattern from the normalized text and checks the example.
--     | Edge cases: provisional 2027 rows count too, since Bills.csv wording differs.
SELECT
    h.session_code,
    m.marker,
    m.normalized_text,
    count(*)                                                       AS n_rows,
    min(h.bill_key)                                                AS example_bill_key,
    min(h.action_text)                                             AS example_text
FROM {{ ref('stg_history_unified') }} AS h
JOIN {{ ref('stg_action_match') }} AS m USING (marker, action_text)
WHERE m.event_type IS NULL
GROUP BY ALL
