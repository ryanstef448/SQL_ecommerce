{{ config(materialized='view') }}

with typed as (
    select
        try_cast(payment_id as bigint) as payment_id,
        try_cast(order_id as bigint) as order_id,
        {{ clean_code('payment_method') }} as payment_method,
        try_cast(amount as decimal(12, 2)) as amount,
        {{ clean_code('payment_status') }} as payment_status,
        {{ parse_timestamp('paid_ts') }} as paid_ts,
        cast(_extracted_at as timestamp) as _extracted_at,
        _source_file,
        _ingested_at,
        row_number() over (partition by payment_id order by _ingested_at) as _dup_rank
    from {{ ref('bronze_payments') }}
)

select
    t.*,
    case
        when t.payment_id is null then 'missing_payment_id'
        when t._dup_rank > 1 then 'duplicate'
        when t.amount is null or t.amount < 0 then 'invalid_amount'
        when so.order_id is null then 'parent_order_rejected'
    end as reject_reason
from typed as t
left join {{ ref('silver_orders') }} as so on t.order_id = so.order_id
