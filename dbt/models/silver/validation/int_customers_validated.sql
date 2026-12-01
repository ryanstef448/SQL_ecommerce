-- Type, standardise and validate every bronze customer row. Each row receives a
-- reject_reason (NULL = clean). Clean rows flow to silver_customers; rejects are
-- quarantined in audit.dq_rejected_rows with their reason.
{{ config(materialized='view') }}

with typed as (
    select
        try_cast(customer_id as bigint) as customer_id,
        {{ proper_case('first_name') }} as first_name,
        {{ proper_case('last_name') }} as last_name,
        {{ clean_code('email') }} as email_raw,
        trim(city) as city,
        upper(trim(state)) as state,
        {{ clean_code('acquisition_channel') }} as acquisition_channel,
        {{ clean_code('loyalty_tier') }} as loyalty_tier,
        {{ parse_timestamp('signup_ts') }} as signup_ts,
        {{ parse_timestamp('updated_at') }} as updated_at,
        cast(_extracted_at as timestamp) as _extracted_at,
        _source_file,
        _ingested_at
    from {{ ref('bronze_customers') }}
),

ranked as (
    select
        *,
        case
            when regexp_full_match(email_raw, '[^@\s]+@[^@\s]+\.[a-z]{2,}') then email_raw
        end as email,
        row_number() over (
            partition by customer_id, updated_at order by _ingested_at
        ) as _dup_rank
    from typed
)

select
    *,
    coalesce(email_raw is not null and email is null, false) as is_email_malformed,
    case
        when customer_id is null then 'missing_customer_id'
        when _dup_rank > 1 then 'duplicate'
        when signup_ts is null or updated_at is null then 'invalid_timestamp'
    end as reject_reason
from ranked
