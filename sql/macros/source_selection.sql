{#
  Which source feeds each session (D-05, D-28).

  Normal build: 2016-2022 from LegiScan, 2023-2027 from LIS. LegiScan also holds 2023 and 2024,
  but only the overlap check reads them.

  Overlap build (dbt var overlap_source = 'legiscan', run by ingest/overlap_check.py into its own
  DuckDB file, never the training warehouse): 2023 and 2024 come from LegiScan instead, through
  exactly the same SQL from the shared schema on. Comparing the two builds bill by bill is the
  D-28 gate, and comparing their feature tables is the D-29 source-parity test.

  Only the bill-fact tables switch source (history, bills, sponsors, votes, versions, dockets).
  Dimension tables (members, committees, LegiScan people) stay shared: they name people and
  committees, they do not record what happened to a bill.
#}

{% macro overlap_sessions() -%}
    ('20231', '20241')
{%- endmacro %}

{% macro is_overlap_build() -%}
    {{ return(var('overlap_source', 'lis') == 'legiscan') }}
{%- endmacro %}

{# A LIS bronze table, minus the overlap sessions in an overlap build. #}
{% macro lis_bronze(table) -%}
    {%- if is_overlap_build() -%}
        (SELECT * FROM {{ source('bronze', table) }}
         WHERE session_code NOT IN {{ overlap_sessions() }})
    {%- else -%}
        {{ source('bronze', table) }}
    {%- endif -%}
{%- endmacro %}

{# Regular-session LegiScan bill records used as a source (20212 rows fold into 20211, D-35). #}
{% macro legiscan_bill_sessions() -%}
    ('20161', '20171', '20181', '20191', '20201', '20211', '20212', '20221'
    {%- if is_overlap_build() %}, '20231', '20241'{% endif %})
{%- endmacro %}

{# LegiScan history sources: the regular sessions plus both Special Sessions I (D-35, D-27.4). #}
{% macro legiscan_history_sessions() -%}
    ('20161', '20171', '20181', '20191', '20201', '20211', '20212', '20221', '20222'
    {%- if is_overlap_build() %}, '20231', '20241'{% endif %})
{%- endmacro %}

{#
  As-of replay (dbt var asof_date, tests/test_leakage.py): the session a day belongs to. Prefiling
  for a January session opens in July of the year before, so July-December belong to the next
  year's session (the same July 1 boundary as D-24's carryover rule). Used by the replay
  tests and, under D-50, by the live build; never by the training warehouse.
#}
{% macro asof_session_year() -%}
    CAST(year(DATE '{{ var("asof_date") }}')
         + CASE WHEN month(DATE '{{ var("asof_date") }}') >= 7 THEN 1 ELSE 0 END AS INTEGER)
{%- endmacro %}

{#
  Which version of an LIS file with undated fields (Bills.csv, Members.csv, Sponsors.csv) a
  build reads (D-66). Their fields carry no action date (chief patron, introduction date,
  member chamber), so the date filter on events cannot cap them.
  - Training warehouse (no asof_date): the newest version fetched, one per session.
  - As-of build: for each bill (or member, `asof_partition`), the newest version fetched by
    the end of asof_date, Eastern time, that lists it, so a forecast for day d reads a bill's
    fields as they stood that day (invariant 1). A bill that no version fetched by then lists
    (prefiled on d and first downloaded the next morning, or a past session downloaded after
    the fact) takes its oldest version, the closest to the day that exists.
  Why per bill, not one version per session: with one version, a bill first downloaded after
  d was missing from dim_bill while its events and summaries, which other files carry, were
  not, and the live build failed its own assertions (the launch audit, D-67).
  Use it in a QUALIFY: `QUALIFY {{ undated_version_filter('fetched_at_utc', asof_partition=...) }}`,
  optionally with a table alias in the column name.
#}
{% macro asof_fetch_cutoff() -%}
    timezone('America/New_York', CAST(DATE '{{ var("asof_date") }}' + INTERVAL 1 DAY AS TIMESTAMP))
{%- endmacro %}

{% macro undated_version_filter(col, partition='session_code', asof_partition=none) -%}
    {%- if var('asof_date') -%}
    {%- set by = asof_partition or partition -%}
    {{ col }} = coalesce(
        max({{ col }}) FILTER (WHERE {{ col }} < {{ asof_fetch_cutoff() }})
            OVER (PARTITION BY {{ by }}),
        min({{ col }}) OVER (PARTITION BY {{ by }}))
    {%- else -%}
    {{ col }} = max({{ col }}) OVER (PARTITION BY {{ partition }})
    {%- endif -%}
{%- endmacro %}
