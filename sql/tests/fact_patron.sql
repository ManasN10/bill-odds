-- Assertions for fact_patron. Each block returns violating rows.

-- [1] Unique key; every LIS patron type is recognised.
SELECT 'duplicate_key' AS check_name, bill_key || ' ' || person_key || ' ' || patron_role AS detail
FROM {{ ref('fact_patron') }}
GROUP BY bill_key, person_key, patron_role HAVING count(*) > 1

UNION ALL
SELECT 'unknown_patron_role', bill_key || ' ' || person_key
FROM {{ ref('fact_patron') }}
WHERE patron_role IS NULL

UNION ALL
-- [2] Each in-scope bill has exactly one filing chief patron.
SELECT 'chief_patron_count', b.bill_key || ': ' || CAST(coalesce(n, 0) AS VARCHAR)
FROM {{ ref('dim_bill') }} AS b
LEFT JOIN (SELECT bill_key, count(*) AS n FROM {{ ref('fact_patron') }}
           WHERE patron_role = 'chief_patron' GROUP BY bill_key) AS p USING (bill_key)
WHERE b.is_in_scope AND coalesce(n, 0) <> 1

UNION ALL
-- [3] Every chief patron of an in-scope bill has a party, in every session (D-25: for 2027
--     this is a sanity failure that stops publishing, invariant 9).
SELECT 'chief_patron_without_party', p.bill_key || ' ' || p.person_key
FROM {{ ref('fact_patron') }} AS p
JOIN {{ ref('dim_bill') }} AS b USING (bill_key)
WHERE b.is_in_scope AND p.patron_role = 'chief_patron' AND p.party IS NULL

UNION ALL
-- [4] Only the filing chief patron is static-at-introduction (RECON as-of table).
SELECT 'as_of_class', bill_key || ' ' || patron_role || ' ' || as_of_class
FROM {{ ref('fact_patron') }}
WHERE (patron_role = 'chief_patron') <> (as_of_class = 'static-at-introduction')
