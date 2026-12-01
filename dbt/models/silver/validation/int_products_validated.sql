{{ config(materialized='view') }}

with typed as (
    select
        try_cast(p.product_id as bigint) as product_id,
        trim(p.sku) as sku,
        trim(p.product_name) as product_name,
        lower(trim(p.category)) as raw_category_normalized,
        cm.category,
        trim(p.subcategory) as subcategory,
        trim(p.brand) as brand,
        try_cast(p.list_price as decimal(10, 2)) as list_price,
        try_cast(p.unit_cost as decimal(10, 2)) as unit_cost,
        {{ parse_timestamp('p.updated_at') }} as updated_at,
        cast(p._extracted_at as timestamp) as _extracted_at,
        p._source_file,
        p._ingested_at,
        row_number() over (partition by p.product_id order by p._ingested_at) as _dup_rank
    from {{ ref('bronze_products') }} as p
    left join {{ ref('category_map') }} as cm
        on lower(trim(p.category)) = cm.raw_category_normalized
)

select
    *,
    case
        when product_id is null then 'missing_product_id'
        when _dup_rank > 1 then 'duplicate'
        when list_price is null or list_price <= 0 then 'non_positive_price'
        when unit_cost is null or unit_cost < 0 then 'invalid_cost'
        when category is null then 'unmapped_category'
    end as reject_reason
from typed
