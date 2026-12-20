-- Assertions for mart_committee_bi: unique key, rates in range, counts reconcile with the fates.
SELECT 'duplicate row' AS problem, session_code || ' ' || committee_family_key AS detail
FROM {{ ref('mart_committee_bi') }} GROUP BY session_code, committee_family_key HAVING count(*) > 1
UNION ALL
SELECT 'rate out of range', session_code || ' ' || committee_family_key
FROM {{ ref('mart_committee_bi') }}
WHERE kill_rate NOT BETWEEN 0 AND 1 OR no_vote_death_rate NOT BETWEEN 0 AND 1
   OR coalesce(no_vote_share_of_kills, 0) NOT BETWEEN 0 AND 1
   OR coalesce(subcommittee_kill_share, 0) NOT BETWEEN 0 AND 1
   OR coalesce(friction_rate, 0) NOT BETWEEN 0 AND 1
   OR coalesce(substitute_rate, 0) > coalesce(friction_rate, 0)
   OR coalesce(party_line_vote_share, 0) NOT BETWEEN 0 AND 1
   OR median_days_to_first_action < 0
UNION ALL
SELECT 'counts inconsistent', session_code || ' ' || committee_family_key
FROM {{ ref('mart_committee_bi') }}
WHERE n_killed > n_bills_referred OR n_no_vote_deaths > n_killed
   OR n_killed_in_subcommittee > n_killed OR n_reported_amended > n_reported
UNION ALL
SELECT 'referrals do not reconcile', session_code
FROM (SELECT session_code, sum(n_bills_referred) AS n FROM {{ ref('mart_committee_bi') }} GROUP BY 1) AS m
FULL JOIN (SELECT session_code, count(*) AS n FROM {{ ref('label_committee_fate') }} GROUP BY 1) AS f
  USING (session_code)
WHERE m.n IS DISTINCT FROM f.n
UNION ALL
SELECT 'backlog on a closed session', session_code
FROM {{ ref('mart_committee_bi') }}
WHERE NOT is_live_session AND (n_open_now IS NOT NULL OR next_deadline IS NOT NULL)
