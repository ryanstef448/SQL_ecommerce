-- Core sales fact. Grain: one row per order line.
-- Incremental: each run re-processes lines loaded within the look-back window so that
-- late-arriving records (delayed upstream batches) are captured without a full rebuild.
-- The model contract (see _gold_core.yml) blocks unannounced schema changes.
{{
    config(
        materialized='incremental',
        unique_key=['order_id', 'line_number'],
        incremental_strategy='delete+insert',
        on_schema_change='fail'
    )
}}

with items as (
    select soi.*
    from {{ ref('silver_order_items') }} as soi
    {% if is_incremental() %}
        where soi._loaded_at > (
                select max(existing._loaded_at) - interval '{{ var("incremental_lookback_days") }} days'
                from {{ this }} as existing
            )
    {% endif %}
)

select
    cast({{ surrogate_key(['i.order_id', 'i.line_number']) }} as varchar) as order_item_sk,
    cast(i.order_id as bigint) as order_id,
    cast(i.line_number as integer) as line_number,
    cast(c.customer_sk as varchar) as customer_sk,
    cast(o.customer_id as bigint) as customer_id,
    cast(i.product_id as bigint) as product_id,
    cast(strftime(o.order_ts, '%Y%m%d') as integer) as order_date_key,
    cast(o.order_ts as timestamp) as order_ts,
    cast(o.channel as varchar) as channel,
    cast(o.order_status as varchar) as order_status,
    cast(o.promo_code is not null as boolean) as is_promo,
    cast(i.quantity as integer) as quantity,
    cast(i.unit_price as decimal(10, 2)) as unit_price,
    cast(i.quantity * i.unit_price as decimal(12, 2)) as gross_amount,
    cast(i.discount_amount as decimal(12, 2)) as discount_amount,
    cast(i.quantity * i.unit_price - i.discount_amount as decimal(12, 2)) as net_amount,
    cast(i.quantity * p.unit_cost as decimal(12, 2)) as cogs_amount,
    cast(i.quantity * i.unit_price - i.discount_amount - i.quantity * p.unit_cost as decimal(12, 2))
        as gross_margin_amount,
    cast(i._loaded_at as timestamp) as _loaded_at
from items as i
inner join {{ ref('silver_orders') }} as o on i.order_id = o.order_id
inner join {{ ref('silver_products') }} as p on i.product_id = p.product_id
-- Point-in-time join: attribute the sale to the customer version valid at order time.
left join {{ ref('dim_customer') }} as c
    on
        o.customer_id = c.customer_id
        and o.order_ts >= c.valid_from
        and o.order_ts < c.valid_to
