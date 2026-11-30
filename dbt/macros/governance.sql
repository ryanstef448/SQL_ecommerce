{#- One-way hash for PII that must remain joinable (e.g. de-duplicating customers across
    systems) but must not be readable in the analyst-facing gold layer. -#}
{% macro hash_pii(column) -%}
    case when {{ column }} is null then null else sha256(lower(trim({{ column }}))) end
{%- endmacro %}

{#- Masked display form: "j***@gmail.com". -#}
{% macro mask_email(column) -%}
    case
        when {{ column }} is null then null
        else left({{ column }}, 1) || '***@' || split_part({{ column }}, '@', 2)
    end
{%- endmacro %}
