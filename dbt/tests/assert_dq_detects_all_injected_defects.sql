-- Every defect the generator injected must be caught by the validation layer, exactly.
-- Skipped for partial (load_until) batch runs, where the manifest describes the full extract.
{{ config(enabled=(var('load_until') == '2100-01-01')) }}

select *
from {{ ref('dq_reconciliation') }}
where not is_match
