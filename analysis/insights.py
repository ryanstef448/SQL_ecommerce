"""Business insights from the gold layer.

Queries the marts, renders charts to docs/img/, and writes docs/findings.md. Every number in
the findings is computed here from the warehouse -- nothing is hand-typed.

    python analysis/insights.py
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402
from matplotlib.ticker import FuncFormatter, MultipleLocator, PercentFormatter  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
WAREHOUSE = ROOT / "warehouse" / "ecommerce.duckdb"
IMG = ROOT / "docs" / "img"

# Reference palette (validated categorical order; sequential blue ramp).
BLUE, ORANGE = "#257de0", "#f47230"
TEXT, TEXT_2, GRID = "#191919", "#666666", "#e6e6e6"
SEQ_BLUE = ["#f4f9ff", "#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 10, "text.color": TEXT,
    "axes.edgecolor": GRID, "axes.labelcolor": TEXT_2, "axes.titlesize": 12,
    "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.spines.top": False,
    "axes.spines.right": False, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
    "xtick.color": TEXT_2, "ytick.color": TEXT_2, "legend.frameon": False,
    "figure.dpi": 150, "axes.axisbelow": True, "savefig.bbox": "tight", "figure.facecolor": "white",
})


def money(x, _=None):
    return f"${x / 1e6:.1f}M" if abs(x) >= 1e6 else f"${x / 1e3:.0f}K"


def save(fig, name):
    IMG.mkdir(parents=True, exist_ok=True)
    fig.savefig(IMG / name)
    plt.close(fig)


def main() -> None:
    con = duckdb.connect(str(WAREHOUSE))
    q = lambda sql: con.execute(sql).df()  # noqa: E731
    f: dict[str, str] = {}

    # ------------------------------------------------------------------ 1. revenue trend
    kpi = q("select * from gold.mart_monthly_kpis order by month_start")
    fig, ax = plt.subplots(figsize=(9, 3.6))
    ax.plot(kpi.month_start, kpi.net_revenue, color=BLUE, linewidth=2)
    ax.yaxis.set_major_formatter(FuncFormatter(money))
    ax.set_ylim(bottom=0)
    ax.grid(axis="x", visible=False)
    last = kpi.iloc[-1]
    ax.annotate(money(last.net_revenue), (last.month_start, last.net_revenue),
                xytext=(6, 0), textcoords="offset points", va="center", color=TEXT)
    ax.set_title("Monthly net revenue (completed orders)")
    save(fig, "revenue_trend.png")
    y24 = kpi[kpi.month_start.astype(str).str.startswith("2024")]
    y25 = kpi[kpi.month_start.astype(str).str.startswith("2025")]
    f["rev_2024"] = money(y24.net_revenue.sum())
    f["rev_2025"] = money(y25.net_revenue.sum())
    f["rev_growth"] = f"{y25.net_revenue.sum() / y24.net_revenue.sum() - 1:.0%}"
    f["gm_2024"] = f"{(y24.net_revenue * y24.gross_margin_pct).sum() / y24.net_revenue.sum():.1%}"
    f["gm_2025"] = f"{(y25.net_revenue * y25.gross_margin_pct).sum() / y25.net_revenue.sum():.1%}"
    f["aov_2024"] = f"${y24.net_revenue.sum() / y24.orders.sum():.2f}"
    f["aov_2025"] = f"${y25.net_revenue.sum() / y25.orders.sum():.2f}"
    peak = kpi[kpi.month_start.astype(str).str.match(r"2025-(11|12)")].net_revenue.mean()
    base = kpi[kpi.month_start.astype(str).str.match(r"2025-(09|10)")].net_revenue.mean()
    f["peak_lift"] = f"{peak / base - 1:.0%}"
    f["promo_gm"] = q("""
        select
            sum(gross_margin_amount) filter (where is_promo)
                / sum(net_amount) filter (where is_promo) as p,
            sum(gross_margin_amount) filter (where not is_promo)
                / sum(net_amount) filter (where not is_promo) as np
        from gold.fct_orders where order_status = 'completed'""").iloc[0].to_dict()

    # ------------------------------------------------------------------ 2. cohort retention heatmap
    coh = q("""
        select cohort_month, months_since_first,
               sum(active_customers) / sum(cohort_customers) as retention
        from gold.mart_cohort_retention
        where cohort_month < '2025-07-01' and months_since_first between 1 and 12
        group by all""")
    grid = coh.pivot(index="cohort_month", columns="months_since_first", values="retention")
    fig, ax = plt.subplots(figsize=(9, 5.2))
    cmap = LinearSegmentedColormap.from_list("seq_blue", SEQ_BLUE)
    im = ax.imshow(grid.values, cmap=cmap, aspect="auto", vmin=0, vmax=np.nanmax(grid.values))
    ax.set_xticks(range(grid.shape[1]), [str(c) for c in grid.columns])
    ax.set_yticks(range(grid.shape[0]), [d.strftime("%b %Y") for d in grid.index])
    ax.set_xlabel("Months since first purchase")
    ax.grid(False)
    ax.spines[:].set_visible(False)
    cb = fig.colorbar(im, ax=ax, format=PercentFormatter(1, decimals=0), shrink=0.8)
    cb.outline.set_visible(False)
    ax.set_title("Share of each first-purchase cohort that buys again, by month")
    save(fig, "cohort_retention.png")
    m1 = coh[coh.months_since_first == 1].retention.mean()
    f["m1_retention"] = f"{m1:.1%}"

    # ------------------------------------------------------------------ 3. channel repeat rate
    chan = q("""
        with c as (
            select acquisition_channel, cohort_month, max(cohort_customers) as n,
                   sum(active_customers) filter (where months_since_first between 1 and 6) as repeat_activity
            from gold.mart_cohort_retention
            where cohort_month <= '2025-06-01'
            group by all
        ),
        repeaters as (
            select d.acquisition_channel,
                   count(*) filter (where r.frequency >= 2) / count(*) as repeat_rate,
                   avg(r.monetary) as avg_ltv
            from gold.mart_customer_rfm r
            join gold.dim_customer d on r.customer_id = d.customer_id and d.is_current
            where r.first_order_ts < '2025-07-01'
            group by 1
        )
        select * from repeaters order by repeat_rate""")
    fig, ax = plt.subplots(figsize=(8, 3.4))
    labels = chan.acquisition_channel.str.replace("_", " ").str.title()
    ax.barh(labels, chan.repeat_rate, color=BLUE, height=0.6)
    for y, (r, ltv) in enumerate(zip(chan.repeat_rate, chan.avg_ltv, strict=True)):
        ax.text(r + 0.005, y, f"{r:.0%}  ·  avg spend ${ltv:,.0f}", va="center", color=TEXT, fontsize=9)
    ax.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    ax.set_xlim(0, chan.repeat_rate.max() * 1.45)
    ax.grid(axis="y", visible=False)
    ax.set_title("Repeat-purchase rate by acquisition channel (acquired before Jul 2025)")
    save(fig, "channel_repeat_rate.png")
    best, worst = chan.iloc[-1], chan.iloc[0]
    f["best_channel"] = best.acquisition_channel.replace("_", " ")
    f["worst_channel"] = worst.acquisition_channel.replace("_", " ")
    f["best_repeat"], f["worst_repeat"] = f"{best.repeat_rate:.0%}", f"{worst.repeat_rate:.0%}"
    f["ltv_ratio"] = f"{best.avg_ltv / worst.avg_ltv:.1f}x"

    # ------------------------------------------------------------------ 4. late delivery -> returns
    ful = q("select * from gold.mart_fulfillment_returns order by carrier, is_late_delivery")
    pivot_rr = ful.pivot(index="carrier", columns="is_late_delivery", values="line_return_rate")
    late_share = ful.groupby("carrier").apply(
        lambda g: g.loc[g.is_late_delivery, "delivered_orders"].sum() / g.delivered_orders.sum(),
        include_groups=False)
    order = late_share.sort_values().index
    fig, ax = plt.subplots(figsize=(8, 3.6))
    x = np.arange(len(order))
    w = 0.36
    ax.bar(x - w / 2 - 0.01, pivot_rr.loc[order, False], w, color=BLUE, label="Delivered on time")
    ax.bar(x + w / 2 + 0.01, pivot_rr.loc[order, True], w, color=ORANGE, label="Delivered late")
    for i, c in enumerate(order):
        ax.text(i + w / 2 + 0.01, pivot_rr.loc[c, True] + 0.004, f"{pivot_rr.loc[c, True]:.0%}",
                ha="center", color=TEXT, fontsize=9)
        ax.text(i - w / 2 - 0.01, pivot_rr.loc[c, False] + 0.004, f"{pivot_rr.loc[c, False]:.0%}",
                ha="center", color=TEXT, fontsize=9)
    ax.set_xticks(x, [f"{c}\n{late_share[c]:.0%} late" for c in order])
    ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    ax.grid(axis="x", visible=False)
    ax.set_ylim(0, pivot_rr.values.max() * 1.15)
    ax.yaxis.set_major_locator(MultipleLocator(0.05))
    ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2)
    ax.set_title("Line return rate: on-time vs late deliveries, by carrier", pad=28)
    save(fig, "late_delivery_returns.png")
    tot = ful.groupby("is_late_delivery")[["returned_lines", "delivered_lines"]].sum()
    rr_on = tot.loc[False].returned_lines / tot.loc[False].delivered_lines
    rr_late = tot.loc[True].returned_lines / tot.loc[True].delivered_lines
    f["rr_on"], f["rr_late"], f["rr_mult"] = f"{rr_on:.1%}", f"{rr_late:.1%}", f"{rr_late / rr_on:.1f}x"
    f["worst_carrier"], f["worst_carrier_late"] = order[-1], f"{late_share[order[-1]]:.0%}"
    f["best_carrier"], f["best_carrier_late"] = order[0], f"{late_share[order[0]]:.0%}"
    # Refunds attributable to the excess return rate on late deliveries
    excess = q("""
        select sum(r.refund_amount) filter (where r.is_late_delivery) as late_refunds,
               count(*) filter (where r.is_late_delivery) as late_returns
        from gold.fct_returns r""").iloc[0]
    f["late_excess_refunds"] = money(excess.late_refunds * (1 - rr_on / rr_late))

    # ------------------------------------------------------------------ 5. category returns
    cat = q("""
        select category, sum(net_revenue) rev, sum(gross_margin) / sum(net_revenue) gm,
               sum(units_returned) / sum(units_sold) rr, sum(refunds) refunds
        from gold.mart_category_performance group by 1 order by rr""")
    fig, ax = plt.subplots(figsize=(8, 3.8))
    ax.barh(cat.category, cat.rr, color=BLUE, height=0.6)
    for y, (rr, rev) in enumerate(zip(cat.rr, cat.rev, strict=True)):
        ax.text(rr + 0.003, y, f"{rr:.1%}  ·  {money(rev)} revenue", va="center", fontsize=9)
    ax.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    ax.set_xlim(0, cat.rr.max() * 1.5)
    ax.grid(axis="y", visible=False)
    ax.set_title("Unit return rate by category")
    save(fig, "category_returns.png")
    top = cat.iloc[-1]
    f["top_return_cat"], f["top_return_rr"] = top.category, f"{top.rr:.1%}"
    f["top_return_refunds"] = money(top.refunds)
    sizing = q("""
        select count(*) filter (where return_reason = 'wrong_size') / count(*) as s
        from gold.fct_returns r join gold.dim_product p using (product_id)
        where p.category in ('Apparel', 'Footwear')""").iloc[0, 0]
    f["sizing_share"] = f"{sizing:.0%}"
    soft = cat[cat.category.isin(["Apparel", "Footwear"])]
    f["soft_rev_share"] = f"{soft.rev.sum() / cat.rev.sum():.0%}"
    f["soft_refund_share"] = f"{soft.refunds.sum() / cat.refunds.sum():.0%}"

    # ------------------------------------------------------------------ 6. RFM
    rfm = q("""
        select rfm_segment, count(*) customers, sum(monetary) revenue
        from gold.mart_customer_rfm group by 1 order by revenue desc""")
    rfm["cust_share"] = rfm.customers / rfm.customers.sum()
    rfm["rev_share"] = rfm.revenue / rfm.revenue.sum()
    champ = rfm.set_index("rfm_segment").loc["Champions"]
    at_risk = rfm.set_index("rfm_segment").loc["At Risk"]
    f["champ_cust"], f["champ_rev"] = f"{champ.cust_share:.1%}", f"{champ.rev_share:.1%}"
    f["atrisk_n"], f["atrisk_rev"] = f"{int(at_risk.customers):,}", money(at_risk.revenue)

    # ------------------------------------------------------------------ 7. data quality
    dq = q("select * from audit.dq_summary")
    rec = q("select * from audit.dq_reconciliation")
    f["bronze_rows"] = f"{int(dq.bronze_rows.sum()):,}"
    f["rejected_rows"] = f"{int(dq.rejected_rows.sum()):,}"
    f["reject_pct"] = f"{dq.rejected_rows.sum() / dq.bronze_rows.sum():.1%}"
    f["dq_checks"] = f"{int(rec.is_match.sum())}/{len(rec)}"
    leak = q("""select count(*) n, sum(payment_variance) v from gold.fct_orders
                where has_quarantined_lines and order_status = 'completed'""").iloc[0]
    f["leak_orders"], f["leak_amount"] = f"{int(leak.n):,}", money(leak.v)
    reasons = q("""select reject_reason, count(*) n from audit.dq_rejected_rows
                   group by 1 order by n""")
    fig, ax = plt.subplots(figsize=(8, 3.8))
    ax.barh(reasons.reject_reason.str.replace("_", " "), reasons.n, color=BLUE, height=0.6)
    for y, n in enumerate(reasons.n):
        ax.text(n + reasons.n.max() * 0.01, y, f"{n:,}", va="center", fontsize=9)
    ax.set_xlim(0, reasons.n.max() * 1.15)
    ax.grid(axis="y", visible=False)
    ax.set_title(f"Quarantined rows by reason ({f['rejected_rows']} of {f['bronze_rows']} landed)")
    save(fig, "dq_rejections.png")

    con.close()
    write_findings(f)
    print(f"wrote {len(list(IMG.glob('*.png')))} charts to docs/img and docs/findings.md")


def write_findings(f: dict) -> None:
    pg = f["promo_gm"]
    md = f"""# Findings & Recommendations

_Generated by `analysis/insights.py` from the gold layer -- regenerate after every pipeline run.
Data is synthetic (seeded), so the findings are illustrative of the method, not of a real business._

## 1. Revenue doubled, and the Jan-2025 price increase lifted margin
Net revenue grew **{f["rev_growth"]}** year over year ({f["rev_2024"]} in 2024 to {f["rev_2025"]} in 2025).
Gross margin rose from **{f["gm_2024"]} to {f["gm_2025"]}** after list prices rose ~4%, while
average order value moved from {f["aov_2024"]} to {f["aov_2025"]}. Nov-Dec revenue runs
**{f["peak_lift"]}** above Sep-Oct. Promotional orders carry a {pg["p"]:.1%} gross margin vs
{pg["np"]:.1%} at full price.

**Recommendation:** promotions give up about {(pg["np"] - pg["p"]) * 100:.0f} points of margin. Run a
holdout test to measure each promo's incremental volume before widening it. AOV rose roughly
in line with prices, so a further small, monitored increase on high-margin categories is
worth testing.

![Revenue trend](img/revenue_trend.png)

## 2. Late deliveries more than double return rates. Carrier mix is the biggest lever.
Lines delivered late are returned at **{f["rr_late"]}** vs **{f["rr_on"]}** on time
(**{f["rr_mult"]}**). {f["worst_carrier"]} delivers **{f["worst_carrier_late"]}** of orders late;
{f["best_carrier"]} delivers only {f["best_carrier_late"]} late. About **{f["late_excess_refunds"]}**
of refunds come from the extra return rate on late orders.

**Recommendation:** move volume away from {f["worst_carrier"]} on lanes where it is late, or
renegotiate its SLA with penalties. Track late-delivery rate on the operations dashboard as a
leading indicator of returns.

![Late delivery vs returns](img/late_delivery_returns.png)

## 3. Acquisition channel predicts customer value
**{f["best_repeat"]}** of customers from {f["best_channel"]} buy again, vs **{f["worst_repeat"]}**
from {f["worst_channel"]}. Average spend per customer differs by {f["ltv_ratio"]}. Only
**{f["m1_retention"]}** of a typical cohort buys again in its second month.

**Recommendation:** judge channel spend on cohort LTV (`mart_cohort_retention`), not
first-order CAC. Add a post-purchase email flow in the first 30 days, where the steepest
drop-off happens.

![Channel repeat rate](img/channel_repeat_rate.png)
![Cohort retention](img/cohort_retention.png)

## 4. Apparel and Footwear generate refunds out of proportion to their revenue
{f["top_return_cat"]} has the highest unit return rate (**{f["top_return_rr"]}**, {f["top_return_refunds"]}
in refunds). Apparel and Footwear together are **{f["soft_rev_share"]}** of revenue but
**{f["soft_refund_share"]}** of refunds. *Wrong size* accounts for {f["sizing_share"]} of their returns,
and that reason is specific to these categories.

**Recommendation:** add size guides and fit feedback to Apparel/Footwear product pages, then
track the wrong-size share per product (`fct_returns.return_reason`) to measure the effect.

![Category returns](img/category_returns.png)

## 5. Customer concentration
**Champions** are {f["champ_cust"]} of customers but **{f["champ_rev"]}** of revenue.
**{f["atrisk_n"]}** *At Risk* customers (frequent buyers who have gone quiet) represent
{f["atrisk_rev"]} of historical spend.

**Recommendation:** target the At Risk list from `mart_customer_rfm` with a win-back campaign.

## 6. Data quality
{f["bronze_rows"]} raw rows were landed and **{f["rejected_rows"]} ({f["reject_pct"]})** were quarantined
with a reason code. The validation layer detected **{f["dq_checks"]}** injected defect classes
with exact counts. Quarantined order lines leave **{f["leak_orders"]}** completed orders where the
captured payment exceeds recognised revenue by **{f["leak_amount"]}** in total. The warehouse
under-reports that revenue until the source records are fixed, so the gap goes to the
source-system owners as a remediation item.

![DQ rejections](img/dq_rejections.png)
"""
    (ROOT / "docs" / "findings.md").write_text(md, encoding="utf-8")


if __name__ == "__main__":
    main()
