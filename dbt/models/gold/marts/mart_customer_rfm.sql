-- Recency / Frequency / Monetary segmentation. Grain: one row per purchasing customer.
-- Recency is measured against the last order date in the data (not wall-clock time) so the
-- output is deterministic and reproducible.
with as_of as (
    select cast(max(order_ts) as date) + 1 as as_of_date
    from {{ ref('fct_orders') }}
),

customer_orders as (
    select
        customer_id,
        min(order_ts) as first_order_ts,
        max(order_ts) as last_order_ts,
        count(*) as frequency,
        sum(net_amount) as monetary
    from {{ ref('fct_orders') }}
    where order_status = 'completed'
    group by customer_id
),

scored as (
    select
        co.*,
        date_diff('day', co.last_order_ts, a.as_of_date) as recency_days,
        ntile(5) over (order by co.last_order_ts, co.customer_id) as r_score,
        -- Fixed frequency buckets: NTILE would split tied order-counts arbitrarily.
        case
            when co.frequency >= 6 then 5
            when co.frequency >= 4 then 4
            when co.frequency = 3 then 3
            when co.frequency = 2 then 2
            else 1
        end as f_score,
        ntile(5) over (order by co.monetary, co.customer_id) as m_score
    from customer_orders as co
    cross join as_of as a
)

select
    s.customer_id,
    d.acquisition_channel,
    d.state,
    d.loyalty_tier,
    s.first_order_ts,
    s.last_order_ts,
    s.recency_days,
    s.frequency,
    round(s.monetary, 2) as monetary,
    s.r_score,
    s.f_score,
    s.m_score,
    case
        when s.r_score >= 4 and s.f_score >= 4 then 'Champions'
        when s.r_score >= 3 and s.f_score >= 3 then 'Loyal'
        when s.r_score >= 4 and s.f_score <= 2 then 'New / Promising'
        when s.r_score <= 2 and s.f_score >= 3 then 'At Risk'
        when s.r_score <= 2 and s.f_score <= 2 then 'Hibernating'
        else 'Needs Attention'
    end as rfm_segment
from scored as s
left join {{ ref('dim_customer') }} as d
    on s.customer_id = d.customer_id and d.is_current
