-- No row may be silently dropped: every bronze row is either in silver or quarantined.
select *
from {{ ref('dq_summary') }}
where bronze_rows != silver_rows + rejected_rows
