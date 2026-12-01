{{ config(materialized='view') }}

with typed as (
    select
        try_cast(return_id as bigint) as return_id,
        try_cast(order_id as bigint) as order_id,
        try_cast(line_number as integer) as line_number,
        try_cast(product_id as bigint) as product_id,
        {{ parse_timestamp('return_ts') }} as return_ts,
        {{ clean_code('return_reason') }} as return_reason,
        try_cast(quantity as integer) as quantity,
        try_cast(refund_amount as decimal(10, 2)) as refund_amount,
        cast(_extracted_at as timestamp) as _extracted_at,
        _source_file,
        _ingested_at,
        row_number() over (partition by return_id order by _ingested_at) as _dup_rank
    from {{ ref('bronze_returns') }}
)

select
    t.*,
    case
        when t.return_id is null then 'missing_return_id'
        when t._dup_rank > 1 then 'duplicate'
        when t.return_ts is null then 'invalid_timestamp'
        when t.refund_amount is null or t.refund_amount < 0 then 'invalid_amount'
        when soi.order_id is null then 'parent_line_rejected'
    end as reject_reason
from typed as t
left join {{ ref('silver_order_items') }} as soi
    on t.order_id = soi.order_id and t.line_number = soi.line_number
