-- Monthly first-purchase cohort retention, split by acquisition channel.
-- Grain: one row per (cohort month, acquisition channel, months since first purchase).
-- Roll up by summing active_customers / cohort_customers across channels.
with orders as (
    select
        customer_id,
        cast(date_trunc('month', order_ts) as date) as order_month
    from {{ ref('fct_orders') }}
    where order_status = 'completed'
),

first_purchase as (
    select
        o.customer_id,
        min(o.order_month) as cohort_month,
        any_value(d.acquisition_channel) as acquisition_channel
    from orders as o
    left join {{ ref('dim_customer') }} as d
        on o.customer_id = d.customer_id and d.is_current
    group by o.customer_id
),

activity as (
    select distinct
        f.cohort_month,
        f.acquisition_channel,
        o.customer_id,
        date_diff('month', f.cohort_month, o.order_month) as months_since_first
    from orders as o
    inner join first_purchase as f on o.customer_id = f.customer_id
),

cohort_size as (
    select
        cohort_month,
        acquisition_channel,
        count(*) as cohort_customers
    from first_purchase
    group by all
)

select
    a.cohort_month,
    a.acquisition_channel,
    a.months_since_first,
    cs.cohort_customers,
    count(*) as active_customers,
    round(count(*) / cs.cohort_customers, 4) as retention_rate
from activity as a
inner join cohort_size as cs
    on a.cohort_month = cs.cohort_month and a.acquisition_channel = cs.acquisition_channel
group by a.cohort_month, a.acquisition_channel, a.months_since_first, cs.cohort_customers
