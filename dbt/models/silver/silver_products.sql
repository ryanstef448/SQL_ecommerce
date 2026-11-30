-- Clean, typed, de-duplicated products. Rejected rows: audit.dq_rejected_rows.
select
    product_id,
    sku,
    product_name,
    category,
    subcategory,
    brand,
    list_price,
    unit_cost,
    updated_at,
    _ingested_at
from {{ ref('int_products_validated') }}
where reject_reason is null
