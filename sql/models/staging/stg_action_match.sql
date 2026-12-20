-- Model:   stg_action_match
-- Grain:   one row per distinct (marker, action_text) in stg_history_unified
-- Keys:    unique (marker, action_text)
-- Inputs:  stg_history_unified, seed action_patterns
-- Leakage: none (text classification; no dates)
--
-- Classifies every distinct action string against sql/seeds/action_patterns.csv. This is the
-- SQL twin of scripts/recon/action_vocab.py (normalize + match_action); tests/test_labels.py
-- checks the two agree on every string in the warehouse.

-- [1] What: distinct action strings. | Why: about 1% of the rows, so matching is cheap.
--     | Edge cases: '' (a bare chamber marker) is a string too and matches the `blank` row.
WITH distinct_text AS (
    SELECT DISTINCT marker, action_text FROM {{ ref('stg_history_unified') }}
),

-- [2] What: normalize the text: collapse spaces, then replace tallies, LIS draft ids, bill
--     numbers, dates, times and remaining digits with placeholders, in that order.
--     | Why: the seed patterns are written against the normalized form ("Reported from X
--       (<VOTE>)"), so "(15-Y 7-N)" and "(9-Y 5-N)" are the same action. | Edge cases: the
--       order matters, e.g. tallies before bare numbers; flags copy Python's (the tally and
--       time regexes ignore case, the others do not).
normalized AS (
    SELECT
        marker,
        action_text,
        trim(regexp_replace(
          regexp_replace(
            regexp_replace(
              regexp_replace(
                regexp_replace(
                  regexp_replace(
                    regexp_replace(
                      regexp_replace(trim(action_text), '\s+', ' ', 'g'),
                      '\(\s*\d+\s*-\s*Y\s+\d+\s*-\s*N(?:\s+\d+\s*-\s*A)?(?:\s+\d+\s*-\s*\w+)*\s*\)',
                      '<VOTE>', 'gi'),
                    '\b\d{8}[A-Z](?:-[A-Z]+\d*)?\b', '<DOC>', 'g'),
                  '\b(?:HB|SB|HJ|SJ|HR|SR|HJR|SJR)\s*\d+[A-Z0-9]*\b', '<BILL>', 'g'),
                '\b\d{1,2}/\d{1,2}/\d{2,4}\b', '<DATE>', 'g'),
              '\b\d{1,2}:\d{2}\s*(?:[ap]\.?m\.?)?', '<TIME>', 'gi'),
            '\d+', '<N>', 'g'),
          '\s+', ' ', 'g'))                                     AS normalized_text
    FROM distinct_text
),

-- [3] What: every pattern that matches, honouring chamber_scope and not_pattern.
--     | Why: chamber_scope limits a pattern to some markers; a row with no marker (new-era
--       governor rows) matches every scope, as in match_action. | Edge cases: not_pattern
--       stands in for the lookahead RE2 lacks.
candidates AS (
    SELECT
        n.marker, n.action_text, n.normalized_text,
        p.priority, p.pattern, p.event_type, p.milestone, p.terminal_class, p.is_vote_bearing
    FROM normalized AS n
    JOIN {{ ref('action_patterns') }} AS p
      ON (n.marker = '' OR coalesce(p.chamber_scope, '') IN ('', 'any')
          OR contains(p.chamber_scope, n.marker))
     AND regexp_matches(n.normalized_text, p.pattern, 'i')
     AND (p.not_pattern IS NULL OR NOT regexp_matches(n.normalized_text, p.not_pattern, 'i'))
)

-- [4] What: the first matching pattern by priority, or NULLs when none matches.
--     | Why: first match wins, as in the Python matcher. | Edge cases: unmatched strings
--       stay here with event_type NULL and surface in stg_unmapped_actions.
SELECT
    n.marker,
    n.action_text,
    n.normalized_text,
    c.priority                                                     AS pattern_priority,
    c.pattern                                                      AS matched_pattern,
    c.event_type,
    nullif(c.milestone, 'none')                                    AS milestone,
    nullif(c.terminal_class, 'none')                               AS terminal_class,
    coalesce(c.is_vote_bearing, FALSE)                             AS is_vote_bearing
FROM normalized AS n
LEFT JOIN (
    SELECT * FROM candidates
    QUALIFY row_number() OVER (PARTITION BY marker, action_text ORDER BY priority
                               ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) = 1
) AS c USING (marker, action_text)
