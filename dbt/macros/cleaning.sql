{#- Parse a timestamp string that may arrive in any of the source system's known formats.
    Returns NULL (never errors) when no format matches, so bad values can be quarantined. -#}
{% macro parse_timestamp(column) -%}
    coalesce(
        try_strptime(trim({{ column }}), '%Y-%m-%d %H:%M:%S'),
        try_strptime(trim({{ column }}), '%Y-%m-%dT%H:%M:%SZ'),
        try_strptime(trim({{ column }}), '%m/%d/%Y %H:%M')
    )
{%- endmacro %}

{#- Trim and title-case a single-token proper noun (e.g. "  JOHN " -> "John"). -#}
{% macro proper_case(column) -%}
    case
        when nullif(trim({{ column }}), '') is null then null
        else upper(left(trim({{ column }}), 1)) || lower(substr(trim({{ column }}), 2))
    end
{%- endmacro %}

{#- Normalise a free-text code value: trimmed, lower-case, empty string -> NULL. -#}
{% macro clean_code(column) -%}
    nullif(lower(trim({{ column }})), '')
{%- endmacro %}

{#- Deterministic surrogate key from one or more columns. -#}
{% macro surrogate_key(columns) -%}
    {{ dbt_utils.generate_surrogate_key(columns) }}
{%- endmacro %}
