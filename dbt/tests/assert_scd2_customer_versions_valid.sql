-- SCD2 integrity: exactly one current version per customer, and validity windows that are
-- contiguous (no gaps, no overlaps).
with ordered as (
    select
        customer_id,
        valid_from,
        valid_to,
        lead(valid_from) over (partition by customer_id order by valid_from) as next_valid_from
    from {{ ref('dim_customer') }}
),

current_counts as (
    select
        customer_id,
        count(*) filter (where is_current) as n_current
    from {{ ref('dim_customer') }}
    group by customer_id
)

select
    customer_id,
    'window_gap_or_overlap' as issue
from ordered
where next_valid_from is not null and next_valid_from != valid_to

union all

select
    customer_id,
    'current_version_count_' || n_current as issue
from current_counts
where n_current != 1
