-- Category P&L and return performance. Grain: one row per (month, category).
with sales as (
    select
        cast(date_trunc('month', f.order_ts) as date) as month_start,
        p.category,
        sum(f.quantity) as units_sold,
        sum(f.net_amount) as net_revenue,
        sum(f.cogs_amount) as cogs,
        sum(f.gross_margin_amount) as gross_margin,
        sum(f.discount_amount) as discounts
    from {{ ref('fct_order_items') }} as f
    inner join {{ ref('dim_product') }} as p on f.product_id = p.product_id
    where f.order_status = 'completed'
    group by all
),

returns as (
    select
        cast(date_trunc('month', f.order_ts) as date) as month_start,
        p.category,
        sum(r.quantity) as units_returned,
        sum(r.refund_amount) as refunds
    from {{ ref('fct_returns') }} as r
    inner join {{ ref('fct_order_items') }} as f
        on r.order_id = f.order_id and r.line_number = f.line_number
    inner join {{ ref('dim_product') }} as p on r.product_id = p.product_id
    group by all
)

select
    s.month_start,
    s.category,
    s.units_sold,
    round(s.net_revenue, 2) as net_revenue,
    round(s.cogs, 2) as cogs,
    round(s.gross_margin, 2) as gross_margin,
    round(s.gross_margin / nullif(s.net_revenue, 0), 4) as gross_margin_pct,
    round(s.discounts, 2) as discounts,
    coalesce(r.units_returned, 0) as units_returned,
    round(coalesce(r.units_returned, 0) / s.units_sold, 4) as unit_return_rate,
    round(coalesce(r.refunds, 0), 2) as refunds,
    round(s.gross_margin - coalesce(r.refunds, 0) * (s.gross_margin / nullif(s.net_revenue, 0)), 2)
        as margin_after_returns,
    round(s.net_revenue / sum(s.net_revenue) over (partition by s.month_start), 4)
        as revenue_share_of_month
from sales as s
left join returns as r on s.month_start = r.month_start and s.category = r.category
