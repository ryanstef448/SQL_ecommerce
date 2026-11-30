-- Promotion economics: discount depth vs basket size and margin, by channel.
select
    o.channel,
    coalesce(o.promo_code, 'NO_PROMO') as promo_code,
    count(*) as orders,
    round(avg(o.net_amount), 2) as avg_net_order_value,
    round(avg(o.units), 2) as avg_units,
    round(sum(o.discount_amount) / sum(o.gross_amount), 4) as effective_discount_rate,
    round(sum(o.gross_margin_amount) / sum(o.net_amount), 4) as gross_margin_pct
from {{ ref('fct_orders') }} as o
where o.order_status = 'completed'
group by all
order by o.channel, promo_code
