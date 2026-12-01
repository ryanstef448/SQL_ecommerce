-- Returns fact. Grain: one row per returned order line.
-- Kept separate from fct_order_items so the sales fact stays append-only/incremental while
-- returns (which arrive weeks later) are modelled as their own events.
select
    r.return_id,
    r.order_id,
    r.line_number,
    r.product_id,
    f.customer_sk,
    f.customer_id,
    cast(strftime(r.return_ts, '%Y%m%d') as integer) as return_date_key,
    r.return_ts,
    r.return_reason,
    r.quantity,
    r.refund_amount,
    o.is_late_delivery,
    o.carrier,
    round(date_diff('minute', o.delivered_ts, r.return_ts) / 1440.0, 1) as days_after_delivery
from {{ ref('silver_returns') }} as r
inner join {{ ref('fct_order_items') }} as f
    on r.order_id = f.order_id and r.line_number = f.line_number
inner join {{ ref('fct_orders') }} as o on r.order_id = o.order_id
