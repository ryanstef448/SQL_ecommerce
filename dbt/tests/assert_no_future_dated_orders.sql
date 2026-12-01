-- Business rule: no order in the warehouse may be dated after the extract time.
select
    o.order_id,
    o.order_ts,
    s._extracted_at
from {{ ref('fct_orders') }} as o
inner join {{ ref('silver_orders') }} as s on o.order_id = s.order_id
where o.order_ts > s._extracted_at
