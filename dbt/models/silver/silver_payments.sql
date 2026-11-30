-- Clean, typed, de-duplicated payments. Rejected rows: audit.dq_rejected_rows.
select
    payment_id,
    order_id,
    payment_method,
    amount,
    payment_status,
    paid_ts,
    _ingested_at
from {{ ref('int_payments_validated') }}
where reject_reason is null
