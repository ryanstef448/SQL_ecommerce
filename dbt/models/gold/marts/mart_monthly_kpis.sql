-- Executive KPI trend. Grain: one row per calendar month.
with completed as (
    select * from {{ ref('fct_orders') }}
    where order_status = 'completed'
),

monthly_orders as (
    select
        cast(date_trunc('month', order_ts) as date) as month_start,
        count(*) as orders,
        count(distinct customer_id) as active_customers,
        count(*) filter (where is_first_order) as new_customers,
        sum(units) as units,
        sum(net_amount) as net_revenue,
        sum(gross_margin_amount) as gross_margin,
        avg(case when is_promo then 1.0 else 0.0 end) as promo_order_share,
        avg(case when is_late_delivery then 1.0 else 0.0 end) as late_delivery_rate
    from completed
    group by all
),

monthly_cancellations as (
    select
        cast(date_trunc('month', order_ts) as date) as month_start,
        avg(case when order_status = 'cancelled' then 1.0 else 0.0 end) as cancellation_rate
    from {{ ref('fct_orders') }}
    group by all
),

-- Refunds are attributed to the month the original order was placed (cohort view),
-- so the latest months under-report until their return window closes.
monthly_refunds as (
    select
        cast(date_trunc('month', o.order_ts) as date) as month_start,
        sum(r.refund_amount) as refunds
    from {{ ref('fct_returns') }} as r
    inner join completed as o on r.order_id = o.order_id
    group by all
),

joined as (
    select
        m.*,
        coalesce(rf.refunds, 0) as refunds,
        c.cancellation_rate
    from monthly_orders as m
    left join monthly_refunds as rf on m.month_start = rf.month_start
    left join monthly_cancellations as c on m.month_start = c.month_start
)

select
    month_start,
    orders,
    active_customers,
    new_customers,
    active_customers - new_customers as returning_customers,
    units,
    round(net_revenue, 2) as net_revenue,
    round(net_revenue / orders, 2) as avg_order_value,
    round(gross_margin / net_revenue, 4) as gross_margin_pct,
    round(refunds, 2) as refunds,
    round(refunds / net_revenue, 4) as refund_rate,
    round(net_revenue - refunds, 2) as net_revenue_after_refunds,
    round(promo_order_share, 4) as promo_order_share,
    round(late_delivery_rate, 4) as late_delivery_rate,
    round(cancellation_rate, 4) as cancellation_rate,
    round(net_revenue / lag(net_revenue) over (order by month_start) - 1, 4) as revenue_mom_growth,
    round(net_revenue / lag(net_revenue, 12) over (order by month_start) - 1, 4) as revenue_yoy_growth,
    round(sum(net_revenue) over (
        partition by year(month_start) order by month_start
    ), 2) as revenue_ytd
from joined
order by month_start
