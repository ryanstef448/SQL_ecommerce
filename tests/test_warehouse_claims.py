"""Independent verification of the warehouse and of every headline number in README.md.

Expected values are recomputed here from the raw CSV extract or from the core fact tables,
not read from the marts / audit models that produced the published numbers. A bug in a mart
therefore shows up as a disagreement instead of being silently "confirmed".

Run after `python pipeline.py` (default 100k orders, seed 42):
    .venv/Scripts/python -m pytest tests -q
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import duckdb
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
WAREHOUSE = ROOT / "warehouse" / "ecommerce.duckdb"
README = ROOT / "README.md"
FINDINGS = ROOT / "docs" / "findings.md"
TABLES = ["customers", "products", "orders", "order_items", "payments", "shipments", "returns"]


@pytest.fixture(scope="module")
def con():
    if not WAREHOUSE.exists():
        pytest.skip("warehouse not built; run pipeline.py first")
    c = duckdb.connect(str(WAREHOUSE), read_only=True)
    yield c
    c.close()


@pytest.fixture(scope="module")
def manifest():
    return json.loads((RAW / "_manifest.json").read_text())


@pytest.fixture(scope="module")
def raw():
    return {t: pd.read_csv(RAW / f"{t}.csv", dtype=str, keep_default_na=False) for t in TABLES}


def one(con, sql):
    return con.execute(sql).fetchone()


def readme() -> str:
    """README numbers describe the default run; skip claim checks on any other extract (e.g. CI)."""
    m = json.loads((RAW / "_manifest.json").read_text())
    if (m["seed"], m["target_orders"]) != (42, 100_000):
        pytest.skip("README claims describe the default run (seed 42, 100k orders)")
    return README.read_text(encoding="utf-8")


def claimed(pattern: str, text: str | None = None) -> str:
    m = re.search(pattern, text if text is not None else readme())
    assert m, f"claim not found in README: {pattern}"
    return m.group(1)


def pct(x: float, d: int = 0) -> str:
    return f"{x:.{d}%}"


def money_k(x: float) -> str:
    return f"${x / 1e3:.0f}K"


# ------------------------------------------------------------------ generator / bronze
def test_raw_extract_row_counts_match_manifest_and_bronze(con, raw, manifest):
    for t in TABLES:
        assert len(raw[t]) == manifest["row_counts"][t], t
        assert one(con, f"select count(*) from bronze.bronze_{t}")[0] == len(raw[t]), t
    total = sum(len(raw[t]) for t in TABLES)
    assert f"{total:,}" == claimed(r"Raw rows landed \(bronze\) \| \*\*([\d,]+)\*\*")
    assert f"across {len(TABLES)} source tables" in readme()


@pytest.mark.parametrize("table", ["customers", "products", "order_items", "payments"])
def test_injected_exact_duplicates_exist_in_raw_extract(raw, manifest, table):
    """The manifest is ground truth only if it describes the extract honestly."""
    df = raw[table].drop(columns=[c for c in raw[table].columns if c.startswith("_")])
    assert int(df.duplicated().sum()) == manifest["injected_defects"][table]["exact_duplicate_row"]


def test_injected_non_positive_quantities_exist_in_raw_extract(raw, manifest):
    q = pd.to_numeric(raw["order_items"]["quantity"], errors="coerce")
    # duplicates of a bad row are counted once as duplicate, once as bad quantity upstream
    df = raw["order_items"][q <= 0]
    df = df.drop(columns=[c for c in df.columns if c.startswith("_")]).drop_duplicates()
    assert len(df) == manifest["injected_defects"]["order_items"]["non_positive_quantity"]


# ------------------------------------------------------------------ silver / audit
def test_row_conservation_every_table(con):
    for t in TABLES:
        bronze = one(con, f"select count(*) from bronze.bronze_{t}")[0]
        silver = one(con, f"select count(*) from silver.silver_{t}")[0]
        rej = one(con, f"select count(*) from audit.dq_rejected_rows where source_table = '{t}'")[0]
        assert bronze == silver + rej, t


def test_quarantine_claims(con):
    bronze = sum(one(con, f"select count(*) from bronze.bronze_{t}")[0] for t in TABLES)
    rej, reasons = one(con, "select count(*), count(distinct reject_reason) from audit.dq_rejected_rows")
    cell = claimed(r"Rows quarantined with a reason code \| (.+?) \|")
    assert cell == f"**{rej:,} ({rej / bronze:.1%})**, {reasons} distinct reject reasons"
    assert one(con, "select sum(rejected_rows) from audit.dq_summary")[0] == rej


def test_reconciliation_all_classes_match(con):
    n, matched = one(con, "select count(*), count(*) filter (where is_match) from audit.dq_reconciliation")
    assert n == matched
    assert f"**{matched} / {n}**" in readme()
    assert f"{matched}/{n} reconciliation" in readme()


def test_reconciliation_against_manifest_directly(con, manifest):
    """Spot-check reconciliation without using dq_reconciliation's own mapping."""
    inj = manifest["injected_defects"]
    rej = dict(con.execute("""select source_table || '.' || reject_reason, count(*)
                              from audit.dq_rejected_rows group by 1""").fetchall())
    assert rej["orders.orphan_customer"] == inj["orders"]["orphan_customer_id"]
    assert rej["orders.future_timestamp"] == inj["orders"]["future_order_ts"]
    assert rej["orders.invalid_timestamp"] == inj["orders"]["unparseable_order_ts"]
    assert rej["orders.superseded_version"] == inj["orders"]["redelivered_duplicate"]
    assert rej["order_items.non_positive_quantity"] == inj["order_items"]["non_positive_quantity"]
    assert rej["order_items.orphan_product"] == inj["order_items"]["orphan_product_id"]
    assert rej["products.non_positive_price"] == inj["products"]["non_positive_price"]
    nulled = one(con, "select count(*) from silver.silver_customers where email is null")[0]
    assert nulled == inj["customers"]["null_email"] + inj["customers"]["malformed_email"]


# ------------------------------------------------------------------ gold
def test_gold_row_counts(con):
    lines = one(con, "select count(*) from gold.fct_order_items")[0]
    orders = one(con, "select count(*) from gold.fct_orders")[0]
    cust, versions = one(con, "select count(distinct customer_id), count(*) from gold.dim_customer")
    assert (f"{lines:,} order lines · {orders:,} orders · {cust:,} customers "
            f"({versions:,} SCD2 versions)") in readme()


def test_scd2_exactly_one_current_version(con):
    assert one(con, """select count(*) from (select customer_id from gold.dim_customer
                       group by 1 having count(*) filter (where is_current) <> 1)""")[0] == 0


def test_revenue_reconciles_to_the_cent(con):
    silver = one(con, """
        select round(sum(i.quantity * i.unit_price - i.discount_amount), 2)
        from silver.silver_order_items i join silver.silver_orders o using (order_id)""")[0]
    lines = one(con, "select round(sum(net_amount), 2) from gold.fct_order_items")[0]
    orders = one(con, "select round(sum(net_amount), 2) from gold.fct_orders")[0]
    assert silver == lines == orders


def test_line_fact_has_no_orphan_keys(con):
    assert one(con, """select count(*) from gold.fct_order_items f
                       left join gold.dim_customer c using (customer_sk)
                       where c.customer_sk is null""")[0] == 0
    assert one(con, """select count(*) from gold.fct_order_items f
                       left join gold.dim_product p using (product_id)
                       where p.product_id is null""")[0] == 0


def test_line_fact_is_point_in_time_joined(con):
    """Each line's customer version must be the one valid at order time."""
    assert one(con, """select count(*) from gold.fct_order_items f
                       join gold.dim_customer c using (customer_sk)
                       where not (f.order_ts >= c.valid_from
                                  and (c.valid_to is null or f.order_ts < c.valid_to))""")[0] == 0


# ------------------------------------------------------------------ pipeline run log
def test_latest_pipeline_run_is_green_and_matches_readme(con):
    status, models, passed, warned, failed = one(con, """
        select status, models_ok, tests_passed, tests_warned, tests_failed
        from audit.pipeline_runs order by started_at desc limit 1""")
    assert status == "success" and failed == 0
    unit = len(re.findall(r"^\s*- name:", (ROOT / "dbt/models/_unit_tests/unit_tests.yml").read_text(), re.M))
    data_tests = passed + warned - unit
    assert f"**{models} / {data_tests} / {unit}**" in readme()
    assert f"### Testing ({passed + warned} tests" in readme()


# ------------------------------------------------------------------ business findings
def test_late_delivery_return_rates(con):
    rows = con.execute("""
        with lines as (
            select o.is_late_delivery, f.order_id, f.line_number
            from gold.fct_order_items f join gold.fct_orders o using (order_id)
            where o.delivered_ts is not null
        ), ret as (select distinct order_id, line_number from gold.fct_returns)
        select l.is_late_delivery, count(r.order_id)::double / count(*)
        from lines l left join ret r using (order_id, line_number) group by 1""").fetchall()
    rr = dict(rows)
    claim = claimed(r"Late deliveries more than double return rates\*\* \((.+?) of lines\)")
    assert claim == f"{rr[True]:.1%} vs {rr[False]:.1%}"
    assert rr[True] / rr[False] > 2


def test_carrier_lateness(con):
    # Population = delivered, completed orders with at least one recognised line (the
    # mart's grain). Including the ~1% of orders whose lines were all quarantined moves
    # OnTrac from 33.50% to 33.56%, across the rounding boundary.
    late = dict(con.execute("""
        select carrier, avg(is_late_delivery::int) from gold.fct_orders
        where delivered_ts is not null and order_status = 'completed' and line_count > 0
        group by 1""").fetchall())
    worst = max(late, key=late.get)
    best = min(late, key=late.get)
    f = FINDINGS.read_text(encoding="utf-8")
    assert f"{worst} delivers **{late[worst]:.0%}** of orders late" in f
    assert f"{best} delivers only {late[best]:.0%} late" in f
    # README: "Two carriers deliver a third of their orders late."
    m = re.search(r"(\w+) carriers deliver a third of their orders late", readme())
    if m:
        n_third = sum(round(v * 3) / 3 >= 1 / 3 and v >= 0.30 for v in late.values())
        words = {"One": 1, "Two": 2, "Three": 3}
        assert words[m.group(1)] == n_third, late


def test_channel_repeat_rate_and_spend(con):
    rows = con.execute("""
        with o as (
            select customer_id, count(*) n, sum(net_amount) spend, min(order_ts) first_ts
            from gold.fct_orders where order_status <> 'cancelled' group by 1
        )
        select d.acquisition_channel, avg((n >= 2)::int) repeat_rate, avg(spend) spend
        from o join gold.dim_customer d on o.customer_id = d.customer_id and d.is_current
        where first_ts < '2025-07-01' group by 1""").df().set_index("acquisition_channel")
    claim = claimed(r"email-referral customers repeat at (\d+%) vs (?:\d+%) for paid social")
    assert claim == pct(rows.loc["email_referral", "repeat_rate"])
    assert claimed(r"repeat at \d+% vs (\d+%) for paid social") == pct(rows.loc["paid_social", "repeat_rate"])
    ratio = rows.loc["email_referral", "spend"] / rows.loc["paid_social", "spend"]
    assert claimed(r"with ([\d.]+x) the spend") == f"{ratio:.1f}x"
    assert rows.repeat_rate.idxmax() == "email_referral" and rows.repeat_rate.idxmin() == "paid_social"


def test_apparel_footwear_refund_concentration(con):
    rev = con.execute("""
        select p.category in ('Apparel', 'Footwear') soft, sum(f.net_amount)
        from gold.fct_order_items f join gold.dim_product p using (product_id)
        where f.order_status <> 'cancelled' group by 1""").fetchall()
    ref = con.execute("""
        select p.category in ('Apparel', 'Footwear') soft, sum(r.refund_amount)
        from gold.fct_returns r join gold.dim_product p using (product_id) group by 1""").fetchall()
    rev, ref = dict(rev), dict(ref)
    rev_share = rev[True] / (rev[True] + rev[False])
    ref_share = ref[True] / (ref[True] + ref[False])
    assert claimed(r"Apparel and Footwear are (\d+%) of revenue") == pct(rev_share)
    assert claimed(r"of revenue but (\d+%) of refunds") == pct(ref_share)


def test_unmatched_payment_gap(con):
    n, gap = one(con, """select count(*), sum(payment_variance)::double from gold.fct_orders
                         where has_quarantined_lines and order_status = 'completed'""")
    # independent: payment captured minus recognised order total for those orders
    indep = one(con, """select sum(payment_amount - order_total)::double from gold.fct_orders
                        where has_quarantined_lines and order_status = 'completed'""")[0]
    assert gap == pytest.approx(indep, abs=0.01)
    assert claimed(r"leave \*\*(\$\d+K)\*\* of captured payments") == money_k(gap)
    assert f"**{n:,}** completed orders" in FINDINGS.read_text(encoding="utf-8")


def test_findings_numbers_match_readme():
    """Numbers quoted in both documents must agree."""
    f = FINDINGS.read_text(encoding="utf-8")
    section = readme().split("Key business findings")[1].split("![")[0]
    for token in re.findall(r"\$\d+K|\d+\.\d%|\d+%", section):
        assert token in f, token
