{{ config(materialized='view') }}

with typed as (
    select
        try_cast(order_id as bigint) as order_id,
        try_cast(line_number as integer) as line_number,
        try_cast(product_id as bigint) as product_id,
        try_cast(quantity as integer) as quantity,
        try_cast(unit_price as decimal(10, 2)) as unit_price,
        coalesce(try_cast(discount_amount as decimal(10, 2)), 0) as discount_amount,
        try_cast(_loaded_at as timestamp) as _loaded_at,
        cast(_extracted_at as timestamp) as _extracted_at,
        _source_file,
        _ingested_at,
        row_number() over (
            partition by order_id, line_number order by _ingested_at
        ) as _dup_rank
    from {{ ref('bronze_order_items') }}
),

known_products as (
    select distinct try_cast(product_id as bigint) as product_id
    from {{ ref('bronze_products') }}
)

select
    t.*,
    case
        when t.order_id is null or t.line_number is null then 'missing_key'
        when t._dup_rank > 1 then 'duplicate'
        when t.quantity is null or t.quantity <= 0 then 'non_positive_quantity'
        when t.unit_price is null or t.unit_price <= 0 then 'non_positive_price'
        when kp.product_id is null then 'orphan_product'
        when sp.product_id is null then 'product_rejected'
        when so.order_id is null then 'parent_order_rejected'
    end as reject_reason
from typed as t
left join known_products as kp on t.product_id = kp.product_id
left join {{ ref('silver_products') }} as sp on t.product_id = sp.product_id
left join {{ ref('silver_orders') }} as so on t.order_id = so.order_id
