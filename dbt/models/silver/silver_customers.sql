-- Clean, typed, de-duplicated customers. Rejected rows: audit.dq_rejected_rows.
select
    customer_id,
    first_name,
    last_name,
    email,
    is_email_malformed,
    city,
    state,
    acquisition_channel,
    loyalty_tier,
    signup_ts,
    updated_at,
    _extracted_at,
    _ingested_at
from {{ ref('int_customers_validated') }}
where reject_reason is null
