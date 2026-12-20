-- Model:   mart_topic_velocity
-- Grain:   one row per (session_code, topic, as_of_date)
-- Keys:    unique (session_code, topic, as_of_date)
-- Inputs:  none yet
-- Leakage: diagnostic only (D-45).
--
-- A placeholder with its final columns and no rows. There is no topic source for the live
-- session: the LIS subject index (ci_bill_subjects) covers 2023 and 2024 only and is absent from
-- the new LIS files (2025-2027); LegiScan's subjects cover 2017, 2021 Special Session I and
-- 2022-2024 only; both are current-only (D-29). Topics wait for tags made from introduced text
-- (Phase 6), and mean_forecast for the Phase 3 forecasts. Creating the view now fixes the
-- contract the dashboards code against.
--
-- Metrics, once filled:
--   n_active_bills   bills tagged with the topic and still open on as_of_date.
--   mean_forecast    the mean primary-target forecast over those bills.
--   momentum_7d      mean_forecast on as_of_date minus mean_forecast 7 days earlier, over the
--                    bills open on both days.

-- [1] What: the empty contract. | Why: see the header. | Edge cases: WHERE FALSE keeps it empty.
SELECT
    CAST(NULL AS VARCHAR)  AS session_code,
    CAST(NULL AS VARCHAR)  AS topic,
    CAST(NULL AS DATE)     AS as_of_date,
    CAST(NULL AS BIGINT)   AS n_active_bills,
    CAST(NULL AS DOUBLE)   AS mean_forecast,
    CAST(NULL AS DOUBLE)   AS momentum_7d
WHERE FALSE
