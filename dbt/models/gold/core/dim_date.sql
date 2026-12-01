-- Calendar dimension. Grain: one row per day.
select
    cast(strftime(d, '%Y%m%d') as integer) as date_key,
    cast(d as date) as date_day,
    year(d) as year,
    quarter(d) as quarter,
    month(d) as month,
    strftime(d, '%B') as month_name,
    cast(date_trunc('month', d) as date) as month_start,
    weekofyear(d) as iso_week,
    isodow(d) as day_of_week,
    strftime(d, '%A') as day_name,
    isodow(d) in (6, 7) as is_weekend,
    month(d) in (11, 12) as is_peak_season
from range(date '2023-01-01', date '2027-01-01', interval 1 day) as t (d)  -- noqa: AL05
