{#- Standard bronze ingestion: land the raw extract as-is (all VARCHAR, no cleaning),
    stamp lineage columns, and honour the load_until watermark for batch simulation. -#}
{% macro bronze_ingest(source_table, has_loaded_at=false) -%}
select
    src.*,
    '{{ source_table }}.csv' as _source_file,
    current_timestamp as _ingested_at
from {{ source('raw', source_table) }} as src
{%- if has_loaded_at %}
where try_cast(src._loaded_at as timestamp) <= cast('{{ var("load_until") }}' as timestamp)
{%- endif %}
{%- endmacro %}
