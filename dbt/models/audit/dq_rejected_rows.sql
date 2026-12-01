-- Quarantine table: every bronze row that failed validation, with its reason and the
-- full original payload (as JSON) so data stewards can triage and replay it.
{% set entities = {
    'customers': "cast(customer_id as varchar) || '@' || coalesce(cast(updated_at as varchar), '?')",
    'products': "cast(product_id as varchar)",
    'orders': "cast(order_id as varchar)",
    'order_items': "cast(order_id as varchar) || '-' || cast(line_number as varchar)",
    'payments': "cast(payment_id as varchar)",
    'shipments': "shipment_id",
    'returns': "cast(return_id as varchar)",
} %}

{% for entity, key_expr in entities.items() %}
    select
        '{{ entity }}' as source_table,
        {{ key_expr }} as record_key,
        reject_reason,
        _source_file,
        _ingested_at,
        to_json(v) as record_payload
    -- the row alias "v" is consumed by to_json(v) above
    from {{ ref('int_' ~ entity ~ '_validated') }} as v  -- noqa: AL05
    where reject_reason is not null
    {% if not loop.last %}union all{% endif %}
{% endfor %}
