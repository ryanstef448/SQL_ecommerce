-- Customer dimension, Slowly Changing Dimension Type 2.
-- Grain: one row per customer per version (address or loyalty-tier change).
-- PII governance: names and raw email never leave silver; gold carries a SHA-256 email
-- hash (joinable, not readable) and the email domain only.
with versions as (
    select
        *,
        row_number() over (partition by customer_id order by updated_at) as version_number,
        lead(updated_at) over (partition by customer_id order by updated_at) as next_updated_at
    from {{ ref('silver_customers') }}
)

select
    {{ surrogate_key(['customer_id', 'updated_at']) }} as customer_sk,
    customer_id,
    {{ hash_pii('email') }} as email_hash,
    split_part(email, '@', 2) as email_domain,
    email is not null as has_valid_email,
    city,
    state,
    acquisition_channel,
    loyalty_tier,
    cast(signup_ts as date) as signup_date,
    version_number,
    -- First version is back-dated so every order resolves to a version.
    case when version_number = 1 then timestamp '1900-01-01' else updated_at end as valid_from,
    coalesce(next_updated_at, timestamp '9999-12-31') as valid_to,
    next_updated_at is null as is_current
from versions
