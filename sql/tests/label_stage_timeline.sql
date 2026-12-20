-- Assertions for label_stage_timeline: unique (bill, milestone); milestones in order.
SELECT 'duplicate milestone' AS problem, bill_key AS detail
FROM {{ ref('label_stage_timeline') }} GROUP BY bill_key, milestone HAVING count(*) > 1
UNION ALL
SELECT 'bad milestone', bill_key FROM {{ ref('label_stage_timeline') }}
WHERE milestone NOT IN ('M1', 'M2', 'M3', 'M4')
UNION ALL
SELECT 'M4 before M3', m4.bill_key
FROM {{ ref('label_stage_timeline') }} AS m4
JOIN {{ ref('label_stage_timeline') }} AS m3
  ON m3.bill_key = m4.bill_key AND m3.milestone = 'M3'
WHERE m4.milestone = 'M4' AND m4.reached_date < m3.reached_date
UNION ALL
SELECT 'enacted without M3', o.bill_key
FROM {{ ref('label_bill_outcome') }} AS o
LEFT JOIN {{ ref('label_stage_timeline') }} AS t ON t.bill_key = o.bill_key AND t.milestone = 'M3'
WHERE o.enacted = 1 AND t.bill_key IS NULL
