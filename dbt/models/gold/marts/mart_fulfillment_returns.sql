-- Carrier performance and its downstream effect on returns.
-- Grain: one row per (carrier, late-delivery flag).
with delivered_lines as (
    select
        o.carrier,
        o.is_late_delivery,
        o.order_id,
        o.days_to_deliver,
        f.line_number
    from {{ ref('fct_orders') }} as o
    inner join {{ ref('fct_order_items') }} as f on o.order_id = f.order_id
    where o.order_status = 'completed' and o.delivered_ts is not null
),

line_returns as (
    select
        order_id,
        line_number,
        return_reason
    from {{ ref('fct_returns') }}
)

select
    d.carrier,
    d.is_late_delivery,
    count(distinct d.order_id) as delivered_orders,
    count(*) as delivered_lines,
    round(avg(d.days_to_deliver), 2) as avg_days_to_deliver,
    count(r.order_id) as returned_lines,
    round(count(r.order_id) / count(*), 4) as line_return_rate,
    count(*) filter (where r.return_reason = 'arrived_late') as returns_citing_late_arrival
from delivered_lines as d
left join line_returns as r
    on d.order_id = r.order_id and d.line_number = r.line_number
group by all
order by d.carrier, d.is_late_delivery
