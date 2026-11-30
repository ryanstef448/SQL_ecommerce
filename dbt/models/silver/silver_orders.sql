-- Clean, typed, de-duplicated orders. Rejected rows: audit.dq_rejected_rows.
select
    order_id,
    customer_id,
    order_ts,
    channel,
    order_status,
    promo_code,
    shipping_fee,
    shipping_city,
    shipping_state,
    _loaded_at,
    _extracted_at,
    _ingested_at
from {{ ref('int_orders_validated') }}
where reject_reason is null
