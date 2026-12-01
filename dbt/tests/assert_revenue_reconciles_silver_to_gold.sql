-- Revenue must be identical across layers: silver lines -> line fact -> order fact.
with silver as (
    select sum(quantity * unit_price - discount_amount) as net
    from {{ ref('silver_order_items') }}
),

line_fact as (
    select sum(net_amount) as net from {{ ref('fct_order_items') }}
),

order_fact as (
    select sum(net_amount) as net from {{ ref('fct_orders') }}
)

select
    s.net as silver_net,
    l.net as line_fact_net,
    o.net as order_fact_net
from silver as s
cross join line_fact as l
cross join order_fact as o
where abs(s.net - l.net) > 0.01 or abs(l.net - o.net) > 0.01
