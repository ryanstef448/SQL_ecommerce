-- Audits DQ coverage against ground truth: compares the defects the generator injected
-- (from _manifest.json) with what the validation layer actually caught.
with manifest as (
    select to_json(injected_defects) as d
    from {{ source('generator', 'manifest') }}
),

-- Unpivot the manifest's nested {table: {defect: count}} object into rows.
injected_defects as (
    select
        tbl.table_name,
        dfc.defect_name,
        cast(json_extract(m.d, '$.' || tbl.table_name || '.' || dfc.defect_name) as integer)
            as n_injected
    from manifest as m
    cross join unnest(json_keys(m.d)) as tbl (table_name)
    cross join unnest(json_keys(m.d, '$.' || tbl.table_name)) as dfc (defect_name)
),

-- Which validation outcome is expected to catch each class of injected defect.
-- Cosmetic defects (casing / whitespace noise) are cleaned, not rejected, so are not listed.
defect_to_check (table_name, defect_name, check_name) as (
    values
    ('customers', 'exact_duplicate_row', 'duplicate'),
    ('customers', 'null_email', 'invalid_email_nulled'),
    ('customers', 'malformed_email', 'invalid_email_nulled'),
    ('products', 'exact_duplicate_row', 'duplicate'),
    ('products', 'non_positive_price', 'non_positive_price'),
    ('orders', 'redelivered_duplicate', 'superseded_version'),
    ('orders', 'orphan_customer_id', 'orphan_customer'),
    ('orders', 'future_order_ts', 'future_timestamp'),
    ('orders', 'unparseable_order_ts', 'invalid_timestamp'),
    ('order_items', 'exact_duplicate_row', 'duplicate'),
    ('order_items', 'non_positive_quantity', 'non_positive_quantity'),
    ('order_items', 'orphan_product_id', 'orphan_product'),
    ('order_items', 'child_of_rejected_parent', 'parent_rejected'),
    ('payments', 'exact_duplicate_row', 'duplicate')
),

expected as (
    select
        map.table_name as source_table,
        map.check_name,
        sum(inj.n_injected) as injected
    from defect_to_check as map
    inner join injected_defects as inj
        on map.table_name = inj.table_name and map.defect_name = inj.defect_name
    group by all
),

detected as (
    select
        source_table,
        case
            when
                source_table = 'order_items'
                and reject_reason in ('product_rejected', 'parent_order_rejected')
                then 'parent_rejected'
            else reject_reason
        end as check_name,
        count(*) as detected
    from {{ ref('dq_rejected_rows') }}
    group by all

    union all

    select
        'customers' as source_table,
        'invalid_email_nulled' as check_name,
        count(*) as detected
    from {{ ref('silver_customers') }}
    where email is null
)

select
    e.source_table,
    e.check_name,
    e.injected,
    coalesce(d.detected, 0) as detected,
    coalesce(d.detected, 0) = e.injected as is_match
from expected as e
left join detected as d
    on e.source_table = d.source_table and e.check_name = d.check_name
order by e.source_table, e.check_name
