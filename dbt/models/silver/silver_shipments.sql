-- Clean, typed, de-duplicated shipments. Rejected rows: audit.dq_rejected_rows.
select
    shipment_id,
    order_id,
    carrier,
    shipped_ts,
    delivered_ts,
    promised_days,
    _ingested_at
from {{ ref('int_shipments_validated') }}
where reject_reason is null
