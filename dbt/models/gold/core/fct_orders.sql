-- Order-level fact with fulfilment and payment attributes.
-- Grain: one row per order.
with lines as (
    select
        order_id,
        count(*) as line_count,
        sum(quantity) as units,
        sum(gross_amount) as gross_amount,
        sum(discount_amount) as discount_amount,
        sum(net_amount) as net_amount,
        sum(cogs_amount) as cogs_amount,
        sum(gross_margin_amount) as gross_margin_amount
    from {{ ref('fct_order_items') }}
    group by order_id
),

quarantined_lines as (
    select distinct order_id
    from {{ ref('int_order_items_validated') }}
    where reject_reason is not null and order_id is not null
),

payments as (
    select
        order_id,
        sum(amount) as payment_amount,
        min(payment_method) as payment_method
    from {{ ref('silver_payments') }}
    group by order_id
),

orders as (
    select
        o.*,
        case
            when o.order_status = 'completed'
                then row_number() over (
                        partition by o.customer_id, o.order_status order by o.order_ts, o.order_id
                    )
        end as customer_order_number,
        case
            when o.order_status = 'completed'
                then lag(o.order_ts) over (
                        partition by o.customer_id, o.order_status order by o.order_ts, o.order_id
                    )
        end as previous_order_ts
    from {{ ref('silver_orders') }} as o
)

select
    o.order_id,
    c.customer_sk,
    o.customer_id,
    cast(strftime(o.order_ts, '%Y%m%d') as integer) as order_date_key,
    o.order_ts,
    o.channel,
    o.order_status,
    o.promo_code,
    o.promo_code is not null as is_promo,
    coalesce(l.line_count, 0) as line_count,
    coalesce(l.units, 0) as units,
    coalesce(l.gross_amount, 0) as gross_amount,
    coalesce(l.discount_amount, 0) as discount_amount,
    coalesce(l.net_amount, 0) as net_amount,
    coalesce(l.cogs_amount, 0) as cogs_amount,
    coalesce(l.gross_margin_amount, 0) as gross_margin_amount,
    o.shipping_fee,
    coalesce(l.net_amount, 0) + o.shipping_fee as order_total,
    p.payment_amount,
    p.payment_method,
    p.payment_amount - (coalesce(l.net_amount, 0) + o.shipping_fee) as payment_variance,
    q.order_id is not null as has_quarantined_lines,
    s.carrier,
    s.shipped_ts,
    s.delivered_ts,
    round(date_diff('minute', o.order_ts, s.shipped_ts) / 1440.0, 2) as days_to_ship,
    round(date_diff('minute', o.order_ts, s.delivered_ts) / 1440.0, 2) as days_to_deliver,
    case
        when s.delivered_ts is null then null
        else s.delivered_ts > o.order_ts + to_days(s.promised_days)
    end as is_late_delivery,
    o.customer_order_number,
    o.customer_order_number = 1 as is_first_order,
    date_diff('day', o.previous_order_ts, o.order_ts) as days_since_previous_order
from orders as o
left join lines as l on o.order_id = l.order_id
left join payments as p on o.order_id = p.order_id
left join quarantined_lines as q on o.order_id = q.order_id
left join {{ ref('silver_shipments') }} as s on o.order_id = s.order_id
left join {{ ref('dim_customer') }} as c
    on
        o.customer_id = c.customer_id
        and o.order_ts >= c.valid_from
        and o.order_ts < c.valid_to
