-- Product dimension. Grain: one row per product.
select
    product_id,
    sku,
    product_name,
    category,
    subcategory,
    brand,
    list_price,
    unit_cost,
    round((list_price - unit_cost) / list_price, 4) as list_margin_pct,
    case
        when list_price < 25 then 'Under $25'
        when list_price < 75 then '$25-$75'
        when list_price < 200 then '$75-$200'
        else '$200+'
    end as price_band
from {{ ref('silver_products') }}
