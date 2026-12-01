-- Finance control: for completed orders with no quarantined lines, the captured payment must
-- equal line revenue + shipping (tolerance: 5 cents for upstream rounding).
{{ config(severity='warn') }}

select
    order_id,
    order_total,
    payment_amount,
    payment_variance
from {{ ref('fct_orders') }}
where
    order_status = 'completed'
    and not has_quarantined_lines
    and abs(payment_variance) > 0.05
