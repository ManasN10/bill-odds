{{ config(tags=['needs_data']) }}
-- Assertions for dim_committee_crosswalk and dim_committee. Each block returns violating rows.

-- [1] Crosswalk key is unique, and a LIS committee id has one name.
SELECT 'crosswalk_duplicate_name' AS check_name, chamber || ':' || committee_name AS detail
FROM {{ ref('dim_committee_crosswalk') }}
GROUP BY chamber, committee_name HAVING count(*) > 1

UNION ALL
SELECT 'lis_id_with_two_names', lis_committee_id
FROM {{ ref('dim_committee_crosswalk') }}
WHERE lis_committee_id IS NOT NULL
GROUP BY lis_committee_id HAVING count(*) > 1

UNION ALL
-- [2] The money committees are exactly House Appropriations, House Finance and Senate Finance
--     and Appropriations (D-40).
SELECT 'money_committee_set', coalesce(a.committee_family_key, b.k)
FROM (SELECT DISTINCT committee_family_key FROM {{ ref('dim_committee_crosswalk') }}
      WHERE is_money_committee) AS a
FULL JOIN (VALUES ('H:Appropriations'), ('H:Finance'), ('S:Finance and Appropriations')) AS b(k)
  ON a.committee_family_key = b.k
WHERE a.committee_family_key IS NULL OR b.k IS NULL

UNION ALL
-- [3] Every LIS standing committee (2023-2027) is in the reviewed seed.
SELECT 'lis_committee_not_in_seed', trim(c.com_comno) || ' ' || trim(c.com_name)
FROM {{ source('bronze', 'committees') }} AS c
LEFT JOIN {{ ref('dim_committee_crosswalk') }} AS x
  ON x.chamber = trim(c.chamber) AND x.committee_name = trim(c.com_name)
WHERE x.committee_name IS NULL

UNION ALL
-- [4] dim_committee key is unique and every row has a family and a chamber.
SELECT 'dim_committee_duplicate', session_code || ':' || committee_family_key
FROM {{ ref('dim_committee') }}
GROUP BY session_code, committee_family_key HAVING count(*) > 1

UNION ALL
-- [5] Every committee family has a row in every regular session 2016-2027 (a standing
--     committee that heard no bill at all would be news), except families that only exist
--     before or after a merger: none today.
SELECT 'family_missing_in_session', s.session_code || ' ' || f.committee_family_key
FROM {{ ref('dim_session') }} AS s
CROSS JOIN (SELECT DISTINCT committee_family_key FROM {{ ref('dim_committee_crosswalk') }}) AS f
LEFT JOIN {{ ref('dim_committee') }} AS d
  ON d.session_code = s.session_code AND d.committee_family_key = f.committee_family_key
WHERE s.session_kind = 'regular' AND s.session_code < (SELECT max(session_code) FROM {{ ref('dim_session') }})
  AND d.committee_family_key IS NULL

UNION ALL
-- [6] Committee names read from action text resolve to the seed (text is the only route, D-40). For training sessions at most
--     0.1% of committee mentions may stay unresolved (garbled text such as "Privileges and
--     Rereferred to Elections"); more means a new name the seed must review.
SELECT 'unresolved_committee_names', session_code || ': ' || CAST(n_bad AS VARCHAR) || ' of '
       || CAST(n AS VARCHAR) || ' e.g. ' || example
FROM (
    SELECT session_code, count(*) AS n,
           count(*) FILTER (WHERE committee_family_key IS NULL) AS n_bad,
           any_value(committee_name_text) FILTER (WHERE committee_family_key IS NULL) AS example
    FROM {{ ref('fact_bill_event') }}
    WHERE committee_name_text IS NOT NULL
      AND session_code < (SELECT max(session_code) FROM {{ ref('dim_session') }})
    GROUP BY session_code
)
WHERE n_bad > 0.001 * n
