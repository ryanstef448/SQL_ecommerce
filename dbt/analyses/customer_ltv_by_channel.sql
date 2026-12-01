-- 12-month customer value by acquisition channel for customers whose first purchase is at
-- least 12 months before the end of the data (so every customer has a full year observed).
with first_orders as (
    select
        customer_id,
        min(order_ts) as first_order_ts
    from {{ ref('fct_orders') }}
    where order_status = 'completed'
    group by customer_id
),

bounds as (
    select max(order_ts) as max_ts from {{ ref('fct_orders') }}
),

first_year as (
    select
        fo.customer_id,
        sum(o.net_amount) as revenue_12m,
        sum(o.gross_margin_amount) as margin_12m,
        count(*) as orders_12m
    from first_orders as fo
    cross join bounds as b
    inner join {{ ref('fct_orders') }} as o
        on
            fo.customer_id = o.customer_id
            and o.order_status = 'completed'
            and o.order_ts < fo.first_order_ts + interval 12 month
    where fo.first_order_ts <= b.max_ts - interval 12 month
    group by fo.customer_id
)

select
    d.acquisition_channel,
    count(*) as customers,
    round(avg(fy.orders_12m), 2) as avg_orders_12m,
    round(avg(fy.revenue_12m), 2) as avg_revenue_12m,
    round(avg(fy.margin_12m), 2) as avg_margin_12m
from first_year as fy
inner join {{ ref('dim_customer') }} as d
    on fy.customer_id = d.customer_id and d.is_current
group by d.acquisition_channel
order by avg_margin_12m desc
