-- Order headers can be re-delivered in later batches; the latest _loaded_at version wins
-- and earlier versions are quarantined as 'superseded_version'.
{{ config(materialized='view') }}

with typed as (
    select
        try_cast(order_id as bigint) as order_id,
        try_cast(customer_id as bigint) as customer_id,
        {{ parse_timestamp('order_ts') }} as order_ts,
        {{ clean_code('channel') }} as channel,
        {{ clean_code('status') }} as order_status,
        nullif(upper(trim(promo_code)), '') as promo_code,
        try_cast(shipping_fee as decimal(10, 2)) as shipping_fee,
        trim(shipping_city) as shipping_city,
        upper(trim(shipping_state)) as shipping_state,
        try_cast(_loaded_at as timestamp) as _loaded_at,
        cast(_extracted_at as timestamp) as _extracted_at,
        _source_file,
        _ingested_at
    from {{ ref('bronze_orders') }}
),

ranked as (
    select
        *,
        row_number() over (
            partition by order_id order by _loaded_at desc, _ingested_at desc
        ) as _version_rank
    from typed
),

known_customers as (
    select distinct customer_id from {{ ref('silver_customers') }}
)

select
    r.*,
    case
        when r.order_id is null then 'missing_order_id'
        when r._version_rank > 1 then 'superseded_version'
        when r.order_ts is null then 'invalid_timestamp'
        when r.order_ts > r._extracted_at then 'future_timestamp'
        when c.customer_id is null then 'orphan_customer'
        when r.order_status not in ('completed', 'cancelled') then 'invalid_status'
        when r.channel not in ('web', 'mobile_app', 'marketplace') then 'invalid_channel'
    end as reject_reason
from ranked as r
left join known_customers as c on r.customer_id = c.customer_id
