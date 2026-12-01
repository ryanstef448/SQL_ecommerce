-- Market-basket analysis: which category pairs are bought together more often than chance?
-- lift > 1 means the pair co-occurs more than independent purchasing would predict.
-- Compile with `dbt compile -s basket_affinity` and run the SQL in target/compiled/.
with order_categories as (
    select distinct
        f.order_id,
        p.category
    from {{ ref('fct_order_items') }} as f
    inner join {{ ref('dim_product') }} as p on f.product_id = p.product_id
    where f.order_status = 'completed'
),

n_orders as (
    select count(distinct order_id) as n from order_categories
),

category_support as (
    select
        category,
        count(*) as orders_with_category
    from order_categories
    group by category
),

pairs as (
    select
        a.category as category_a,
        b.category as category_b,
        count(*) as orders_with_both
    from order_categories as a
    inner join order_categories as b
        on a.order_id = b.order_id and a.category < b.category
    group by all
)

select
    p.category_a,
    p.category_b,
    p.orders_with_both,
    round(p.orders_with_both / n.n, 4) as support,
    round(p.orders_with_both / sa.orders_with_category, 4) as confidence_a_to_b,
    round((p.orders_with_both / n.n) / ((sa.orders_with_category / n.n) * (sb.orders_with_category / n.n)), 2)
        as lift
from pairs as p
cross join n_orders as n
inner join category_support as sa on p.category_a = sa.category
inner join category_support as sb on p.category_b = sb.category
order by lift desc
