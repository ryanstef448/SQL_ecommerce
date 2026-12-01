-- Clean, typed, de-duplicated returns. Rejected rows: audit.dq_rejected_rows.
select
    return_id,
    order_id,
    line_number,
    product_id,
    return_ts,
    return_reason,
    quantity,
    refund_amount,
    _ingested_at
from {{ ref('int_returns_validated') }}
where reject_reason is null
