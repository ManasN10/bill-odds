-- Assertions for mart_topic_velocity: an empty placeholder until Phase 3 and Phase 6 fill it
-- (D-45). When it is filled, replace this with key and range checks.
SELECT 'placeholder has rows' AS problem, CAST(count(*) AS VARCHAR) AS detail
FROM {{ ref('mart_topic_velocity') }} HAVING count(*) > 0
