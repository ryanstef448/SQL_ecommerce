-- Clean, typed, de-duplicated order items. Rejected rows: audit.dq_rejected_rows.
select
    order_id,
    line_number,
    product_id,
    quantity,
    unit_price,
    discount_amount,
    _loaded_at,
    _ingested_at
from {{ ref('int_order_items_validated') }}
where reject_reason is null
