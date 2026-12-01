{{ config(materialized='view') }}

with typed as (
    select
        trim(shipment_id) as shipment_id,
        try_cast(order_id as bigint) as order_id,
        trim(carrier) as carrier,
        {{ parse_timestamp('shipped_ts') }} as shipped_ts,
        {{ parse_timestamp('delivered_ts') }} as delivered_ts,
        try_cast(promised_days as integer) as promised_days,
        cast(_extracted_at as timestamp) as _extracted_at,
        _source_file,
        _ingested_at,
        row_number() over (partition by shipment_id order by _ingested_at) as _dup_rank
    from {{ ref('bronze_shipments') }}
)

select
    t.*,
    case
        when t.shipment_id is null then 'missing_shipment_id'
        when t._dup_rank > 1 then 'duplicate'
        when t.shipped_ts is null then 'invalid_timestamp'
        when t.delivered_ts < t.shipped_ts then 'delivered_before_shipped'
        when so.order_id is null then 'parent_order_rejected'
    end as reject_reason
from typed as t
left join {{ ref('silver_orders') }} as so on t.order_id = so.order_id
