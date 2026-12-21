-- The scheduled end of a session as known on day d (D-49).
-- A session's end is printed on day 1 (scheduled_adjournment_date). In 2021 it changed mid-session:
-- the Governor's call for Special Session I, reported on 2021-02-04, extended the 30-day session,
-- so from that day the expected end was later than Feb 11. Config gives it as Feb 27, an estimate
-- (day 46, the usual length; no dated source confirms it, D-49). A feature on d must read the end known on
-- d: the revised date from schedule_revised_on, the day-1 date before it. Sessions without a
-- revision have NULL schedule_revised_on, and the comparison then falls to the day-1 date.
{% macro scheduled_end_as_of(s, d) -%}
CASE WHEN {{ d }} >= {{ s }}.schedule_revised_on THEN {{ s }}.revised_adjournment_date
     ELSE {{ s }}.scheduled_adjournment_date END
{%- endmacro %}

-- The scheduled length in days as known on d: the day-1 length, or day 1 to the revised end.
{% macro scheduled_length_as_of(s, d) -%}
CASE WHEN {{ d }} >= {{ s }}.schedule_revised_on
     THEN datediff('day', {{ s }}.day_1, {{ s }}.revised_adjournment_date) + 1
     ELSE {{ s }}.scheduled_length_days END
{%- endmacro %}
