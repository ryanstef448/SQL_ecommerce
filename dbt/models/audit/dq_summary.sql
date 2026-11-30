-- Data-quality scorecard per source table: rows landed, rows passed, rows quarantined.
{% set entities = ['customers', 'products', 'orders', 'order_items', 'payments', 'shipments', 'returns'] %}

with landed as (
    {% for e in entities %}
        select
            '{{ e }}' as source_table,
            count(*) as bronze_rows
        from {{ ref('bronze_' ~ e) }}
        {% if not loop.last %}union all{% endif %}
    {% endfor %}
),

passed as (
    {% for e in entities %}
        select
            '{{ e }}' as source_table,
            count(*) as silver_rows
        from {{ ref('silver_' ~ e) }}
        {% if not loop.last %}union all{% endif %}
    {% endfor %}
),

rejected as (
    select
        source_table,
        sum(n) as rejected_rows,
        string_agg(reject_reason || ': ' || n, ', ' order by n desc) as reject_breakdown
    from (
        select
            source_table,
            reject_reason,
            count(*) as n
        from {{ ref('dq_rejected_rows') }}
        group by all
    )
    group by source_table
)

select
    l.source_table,
    l.bronze_rows,
    p.silver_rows,
    coalesce(r.rejected_rows, 0) as rejected_rows,
    round(coalesce(r.rejected_rows, 0) / l.bronze_rows, 4) as rejection_rate,
    r.reject_breakdown
from landed as l
inner join passed as p on l.source_table = p.source_table
left join rejected as r on l.source_table = r.source_table
order by l.source_table
