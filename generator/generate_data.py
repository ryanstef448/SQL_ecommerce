"""Synthetic e-commerce source-system extract generator.

Produces a reproducible, realistic raw extract (customers, products, orders,
order_items, payments, shipments, returns) and then deliberately injects
data-quality defects at known rates. Every injected defect is recorded in
``_manifest.json`` so the warehouse's data-quality layer can be audited
against ground truth.

Behavioural signals baked into the data (so the analytics layer has real
findings to surface):
  * Seasonality: Nov/Dec demand peak and a weekend lift.
  * Customer lifecycles: repeat-purchase propensity differs by acquisition
    channel, producing realistic cohort retention decay.
  * Returns: base return rate varies by category and rises sharply when a
    shipment is delivered late; late-delivery rate varies by carrier.
  * Promotions: discounted orders have lower gross margin.

Usage:
    python generator/generate_data.py --orders 100000 --seed 42 --out data/raw
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

START = datetime(2024, 1, 1)
END = datetime(2025, 12, 31, 23, 59)
# Wall-clock time of the extract (overridable via --extracted-at). Source freshness checks
# and the "no future timestamps" rule are evaluated against this value.
EXTRACTED_AT = datetime.now().replace(second=0, microsecond=0)

FIRST_NAMES = (
    "James Mary Robert Patricia John Jennifer Michael Linda David Elizabeth William Barbara "
    "Richard Susan Joseph Jessica Thomas Sarah Charles Karen Daniel Lisa Matthew Nancy Anthony "
    "Betty Mark Sandra Steven Ashley Andrew Kimberly Joshua Emily Kevin Donna Brian Michelle "
    "Ryan Carol Jacob Amanda Gary Melissa Nicholas Deborah Eric Stephanie Jonathan Rebecca "
    "Priya Wei Mohammed Sofia Luis Aisha Hiro Fatima Mateo Chloe Omar Elena Raj Mei"
).split()
LAST_NAMES = (
    "Smith Johnson Williams Brown Jones Garcia Miller Davis Rodriguez Martinez Hernandez Lopez "
    "Gonzalez Wilson Anderson Thomas Taylor Moore Jackson Martin Lee Perez Thompson White Harris "
    "Sanchez Clark Ramirez Lewis Robinson Walker Young Allen King Wright Scott Torres Nguyen Hill "
    "Flores Green Adams Nelson Baker Hall Rivera Campbell Mitchell Carter Roberts Patel Kim Chen "
    "Shah Singh Okafor Kowalski Rossi Silva Novak"
).split()
EMAIL_DOMAINS = ["gmail.com", "yahoo.com", "outlook.com", "icloud.com", "proton.me", "aol.com"]
# (city, state, population weight)
CITIES = [
    ("New York", "NY", 9), ("Los Angeles", "CA", 7), ("Chicago", "IL", 5), ("Houston", "TX", 4),
    ("Phoenix", "AZ", 3), ("Philadelphia", "PA", 3), ("San Antonio", "TX", 2), ("San Diego", "CA", 2),
    ("Dallas", "TX", 3), ("Austin", "TX", 2), ("Jacksonville", "FL", 2), ("Columbus", "OH", 2),
    ("Charlotte", "NC", 2), ("Seattle", "WA", 3), ("Denver", "CO", 2), ("Boston", "MA", 3),
    ("Nashville", "TN", 2), ("Portland", "OR", 2), ("Atlanta", "GA", 3), ("Miami", "FL", 3),
    ("Minneapolis", "MN", 2), ("Newark", "NJ", 2), ("Pittsburgh", "PA", 1), ("Raleigh", "NC", 1),
]
ACQ_CHANNELS = {  # channel: (share, repeat-purchase probability, mean days between orders)
    "organic_search": (0.30, 0.60, 75),
    "paid_social": (0.25, 0.42, 110),
    "email_referral": (0.15, 0.70, 60),
    "affiliate": (0.15, 0.45, 100),
    "direct": (0.15, 0.66, 70),
}
# category: (n_products, price range, cost ratio, base return rate, subcategories)
CATEGORIES = {
    "Apparel": (90, (12, 120), 0.45, 0.16, ["Tops", "Bottoms", "Outerwear", "Activewear"]),
    "Footwear": (40, (35, 180), 0.50, 0.13, ["Running", "Casual", "Boots"]),
    "Electronics": (60, (15, 600), 0.72, 0.06, ["Audio", "Accessories", "Smart Home", "Wearables"]),
    "Home & Kitchen": (70, (10, 250), 0.55, 0.05, ["Cookware", "Decor", "Storage", "Bedding"]),
    "Beauty": (50, (6, 90), 0.38, 0.04, ["Skincare", "Haircare", "Fragrance"]),
    "Sports & Outdoors": (45, (15, 350), 0.58, 0.06, ["Fitness", "Camping", "Cycling"]),
    "Toys & Games": (30, (8, 120), 0.52, 0.05, ["Board Games", "Puzzles", "STEM"]),
    "Books": (35, (8, 45), 0.60, 0.02, ["Fiction", "Non-Fiction", "Business"]),
}
MODEL_LINES = ["Classic", "Pro", "Essential", "Plus", "Lite", "Max"]
BRANDS = ["Northpeak", "Lumen", "Arbor & Co", "Vela", "Kinetic", "Halcyon", "Oakline", "Pioneer",
          "Brightwave", "Summit", "Cobalt", "Meridian"]
CARRIERS = {"UPS": (2.6, 0.06), "FedEx": (2.4, 0.05), "USPS": (3.4, 0.14), "OnTrac": (3.0, 0.22)}
PROMISED_DAYS = 6
RETURN_REASONS = {
    "Apparel": ["wrong_size", "not_as_described", "changed_mind", "defective"],
    "Footwear": ["wrong_size", "not_as_described", "changed_mind", "defective"],
}
DEFAULT_REASONS = ["defective", "not_as_described", "changed_mind", "damaged_in_transit"]
TS_FORMATS = ["%Y-%m-%d %H:%M:%S", "%m/%d/%Y %H:%M", "%Y-%m-%dT%H:%M:%SZ"]


@dataclass
class Manifest:
    seed: int
    target_orders: int
    row_counts: dict = field(default_factory=dict)
    injected_defects: dict = field(default_factory=dict)

    def add(self, table: str, defect: str, n: int) -> None:
        self.injected_defects.setdefault(table, {})[defect] = int(n)


def season_factor(ts: datetime) -> float:
    month_boost = {11: 1.45, 12: 1.7, 1: 0.85, 2: 0.85, 7: 1.1}.get(ts.month, 1.0)
    weekend = 1.12 if ts.weekday() >= 5 else 1.0
    return month_boost * weekend


def fmt_ts(ts: datetime) -> str:
    return ts.strftime(TS_FORMATS[0])


# --------------------------------------------------------------------------- clean data
def make_products(rng: np.random.Generator) -> pd.DataFrame:
    rows, pid = [], 1000
    for cat, (n, (lo, hi), cost_ratio, _, subs) in CATEGORIES.items():
        for _ in range(n):
            pid += 1
            price = round(float(np.exp(rng.uniform(np.log(lo), np.log(hi)))), 2) - 0.01
            sub = rng.choice(subs)
            brand = rng.choice(BRANDS)
            rows.append({
                "product_id": pid,
                "sku": f"{cat[:3].upper()}-{pid:05d}",
                "product_name": f"{brand} {sub} {rng.choice(MODEL_LINES)} {pid % 97}",
                "category": cat,
                "subcategory": sub,
                "brand": brand,
                "list_price": max(round(price, 2), 4.99),
                "unit_cost": round(price * cost_ratio * rng.uniform(0.9, 1.1), 2),
                "updated_at": fmt_ts(START - timedelta(days=int(rng.integers(1, 400)))),
            })
    return pd.DataFrame(rows)


def make_customers(rng: np.random.Generator, n: int) -> pd.DataFrame:
    span = (END - START).days
    # Acquisition grows over time (business growth): signup density rises roughly linearly
    # from ~40% of its final level in Jan 2024 (inverse-CDF sampling of a ramp density).
    a = 0.4
    u = rng.uniform(0, 1, n)
    offsets = ((-a + np.sqrt(a * a + u * (1 - a * a))) / (1 - a) * span).astype(int)
    channels = rng.choice(list(ACQ_CHANNELS), n, p=[v[0] for v in ACQ_CHANNELS.values()])
    city_idx = rng.choice(len(CITIES), n, p=np.array([c[2] for c in CITIES]) / sum(c[2] for c in CITIES))
    first = rng.choice(FIRST_NAMES, n)
    last = rng.choice(LAST_NAMES, n)
    domains = rng.choice(EMAIL_DOMAINS, n, p=[0.42, 0.13, 0.17, 0.16, 0.07, 0.05])
    rows = []
    for i in range(n):
        signup = START + timedelta(days=int(offsets[i]), minutes=int(rng.integers(0, 1440)))
        cid = 100000 + i
        rows.append({
            "customer_id": cid,
            "first_name": first[i],
            "last_name": last[i],
            "email": f"{first[i].lower()}.{last[i].lower()}{cid % 10000}@{domains[i]}",
            "city": CITIES[city_idx[i]][0],
            "state": CITIES[city_idx[i]][1],
            "acquisition_channel": channels[i],
            "loyalty_tier": "standard",
            "signup_ts": signup,
            "updated_at": signup,
        })
    return pd.DataFrame(rows)


def add_customer_versions(rng: np.random.Generator, customers: pd.DataFrame) -> pd.DataFrame:
    """CDC-style extract: some customers move or get upgraded -> multiple versions per id."""
    movers = customers.sample(frac=0.12, random_state=int(rng.integers(1e9)))
    new_city = rng.choice(len(CITIES), len(movers))
    moves = pd.DataFrame({
        "customer_id": movers["customer_id"].to_numpy(),
        "updated_at": [s + timedelta(days=int(rng.integers(30, 500)), minutes=int(rng.integers(1, 1440)))
                       for s in movers["signup_ts"]],
        "city": [CITIES[j][0] for j in new_city],
        "state": [CITIES[j][1] for j in new_city],
    })
    upgraded = customers.sample(frac=0.08, random_state=int(rng.integers(1e9)))
    upgrades = pd.DataFrame({
        "customer_id": upgraded["customer_id"].to_numpy(),
        "updated_at": [s + timedelta(days=int(rng.integers(60, 600)), minutes=int(rng.integers(1, 1440)))
                       for s in upgraded["signup_ts"]],
        "loyalty_tier": "gold",
    })
    events = pd.concat([moves, upgrades], ignore_index=True)
    events = events[events["updated_at"] < END]
    # Each change event becomes a full-row snapshot: forward-fill unchanged attributes from
    # the customer's previous version, exactly as a CDC extract would deliver it.
    static = customers.drop(columns=["city", "state", "loyalty_tier", "updated_at"])
    events = events.merge(static, on="customer_id")
    out = pd.concat([customers, events], ignore_index=True)
    out = out.sort_values(["customer_id", "updated_at"]).reset_index(drop=True)
    scd_cols = ["city", "state", "loyalty_tier"]
    out[scd_cols] = out.groupby("customer_id")[scd_cols].ffill()
    return out[customers.columns]


def make_orders(rng, customers, products):
    prod_ids = products["product_id"].to_numpy()
    popularity = 1.0 / np.arange(1, len(prod_ids) + 1) ** 0.8
    rng.shuffle(popularity)
    popularity /= popularity.sum()
    price = dict(zip(products["product_id"], products["list_price"], strict=True))

    orders, items, payments, shipments, returns = [], [], [], [], []
    cat_of = dict(zip(products["product_id"], products["category"], strict=True))
    oid, rid, pay_id = 5_000_000, 900_000, 7_000_000
    for c in customers.itertuples(index=False):
        if rng.random() < 0.10:  # registered but never purchased
            continue
        _, p_repeat, mean_gap = ACQ_CHANNELS[c.acquisition_channel]
        t = c.signup_ts + timedelta(hours=float(rng.exponential(24 * 6)))
        while t < END:
            oid += 1
            channel = rng.choice(["web", "mobile_app", "marketplace"], p=[0.52, 0.36, 0.12])
            promo = rng.random() < (0.32 if t.month in (11, 12) else 0.18)
            discount_pct = float(rng.choice([0.10, 0.15, 0.20, 0.25])) if promo else 0.0
            status = "cancelled" if rng.random() < 0.03 else "completed"
            n_items = min(1 + rng.poisson(0.7), 6)
            line_prods = rng.choice(prod_ids, n_items, replace=False, p=popularity)
            subtotal = 0.0
            line_rows = []
            price_drift = 1.04 if t.year == 2025 else 1.0
            for ln, pid in enumerate(line_prods, start=1):
                qty = 1 + rng.poisson(0.25)
                unit_price = round(price[pid] * price_drift, 2)
                disc = round(unit_price * qty * discount_pct, 2)
                subtotal += unit_price * qty - disc
                line_rows.append([oid, ln, int(pid), int(qty), unit_price, disc])
            items.extend(line_rows)
            shipping_fee = 0.0 if subtotal >= 50 else 5.99
            loaded_lag = timedelta(hours=float(rng.exponential(3)))
            if rng.random() < 0.02:  # late-arriving record from a delayed upstream batch
                loaded_lag = timedelta(days=float(rng.uniform(3, 12)))
            orders.append({
                "order_id": oid, "customer_id": c.customer_id, "order_ts": t,
                "channel": channel, "status": status,
                "promo_code": f"SAVE{int(discount_pct * 100)}" if promo else None,
                "shipping_fee": shipping_fee, "shipping_city": c.city, "shipping_state": c.state,
                "_loaded_at": t + loaded_lag,
            })
            pay_id += 1
            payments.append({
                "payment_id": pay_id, "order_id": oid,
                "payment_method": rng.choice(["credit_card", "paypal", "apple_pay", "gift_card"],
                                             p=[0.58, 0.22, 0.15, 0.05]),
                "amount": round(subtotal + shipping_fee, 2),
                "payment_status": "refunded" if status == "cancelled" else "captured",
                "paid_ts": t + timedelta(minutes=float(rng.uniform(0, 5))),
            })
            if status == "completed":
                carrier = rng.choice(list(CARRIERS), p=[0.35, 0.25, 0.28, 0.12])
                mean_transit, late_rate = CARRIERS[carrier]
                shipped = t + timedelta(hours=float(rng.uniform(4, 60)))
                transit = rng.gamma(4, mean_transit / 4)
                if rng.random() < late_rate:
                    transit += rng.uniform(3, 8)
                delivered = shipped + timedelta(days=float(transit))
                is_late = delivered > t + timedelta(days=PROMISED_DAYS)
                shipments.append({
                    "shipment_id": f"SHP{oid}", "order_id": oid, "carrier": carrier,
                    "shipped_ts": shipped,
                    "delivered_ts": delivered if delivered < EXTRACTED_AT else None,
                    "promised_days": PROMISED_DAYS,
                })
                for _, ln, pid, qty, unit_price, disc in line_rows:
                    cat = cat_of[pid]
                    p_ret = CATEGORIES[cat][3] * (2.2 if is_late else 1.0)
                    ret_ts = delivered + timedelta(days=float(rng.uniform(1, 28)))
                    if rng.random() < p_ret and ret_ts < EXTRACTED_AT:
                        rid += 1
                        reasons = RETURN_REASONS.get(cat, DEFAULT_REASONS)
                        if is_late and rng.random() < 0.4:
                            reason = "arrived_late"
                        else:
                            reason = rng.choice(reasons)
                        returns.append({
                            "return_id": rid, "order_id": oid, "line_number": ln, "product_id": pid,
                            "return_ts": ret_ts, "return_reason": reason, "quantity": qty,
                            "refund_amount": round(unit_price * qty - disc, 2),
                        })
            if rng.random() > p_repeat:
                break
            gap_days = rng.exponential(mean_gap) / season_factor(t)
            t = t + timedelta(days=float(max(gap_days, 0.5)))
    item_df = pd.DataFrame(items, columns=["order_id", "line_number", "product_id", "quantity",
                                           "unit_price", "discount_amount"])
    order_df = pd.DataFrame(orders)
    item_df = item_df.merge(order_df[["order_id", "_loaded_at"]], on="order_id")
    return (order_df, item_df, pd.DataFrame(payments), pd.DataFrame(shipments),
            pd.DataFrame(returns))


# --------------------------------------------------------------------------- defects
def pick(rng, df, rate, exclude=None):
    pool = df.index if exclude is None else df.index.difference(exclude)
    n = int(round(len(df) * rate))
    return pd.Index(rng.choice(pool, n, replace=False)) if n else pd.Index([])


def noisy_case(rng, s: str) -> str:
    s = rng.choice([s.upper(), s.lower(), s.title(), s])
    return rng.choice(["  ", " ", ""]) + s + rng.choice(["  ", " ", ""])


def mix_ts_formats(rng, series: pd.Series, rate: float) -> pd.Series:
    out = series.map(lambda x: x.strftime(TS_FORMATS[0]) if pd.notna(x) else None)
    idx = pick(rng, series.to_frame(), rate)
    alt = rng.choice([1, 2], len(idx))
    for i, a in zip(idx, alt, strict=True):
        if pd.notna(series[i]):
            out[i] = series[i].strftime(TS_FORMATS[a])
    return out


def inject_defects(rng, m: Manifest, d: float, customers, products, orders, items,
                   payments, shipments, returns):
    """Inject defects at rates scaled by ``d`` (dirty multiplier). Records ground truth."""
    # ---- customers
    idx = pick(rng, customers, 0.10 * d)
    customers.loc[idx, "first_name"] = [noisy_case(rng, v) for v in customers.loc[idx, "first_name"]]
    customers.loc[idx, "last_name"] = [noisy_case(rng, v) for v in customers.loc[idx, "last_name"]]
    m.add("customers", "whitespace_or_casing_noise", len(idx))
    idx = pick(rng, customers, 0.05 * d)
    customers.loc[idx, "email"] = customers.loc[idx, "email"].str.upper()
    m.add("customers", "uppercase_email", len(idx))
    null_idx = pick(rng, customers, 0.01 * d)
    customers.loc[null_idx, "email"] = None
    m.add("customers", "null_email", len(null_idx))
    bad_idx = pick(rng, customers, 0.005 * d, exclude=null_idx)
    customers.loc[bad_idx, "email"] = customers.loc[bad_idx, "email"].str.replace("@", "_at_")
    m.add("customers", "malformed_email", len(bad_idx))
    customers["signup_ts"] = mix_ts_formats(rng, customers["signup_ts"], 0.3)
    customers["updated_at"] = customers["updated_at"].map(fmt_ts)
    dup = customers.loc[pick(rng, customers, 0.02 * d)]
    customers = pd.concat([customers, dup], ignore_index=True)
    m.add("customers", "exact_duplicate_row", len(dup))

    # ---- products
    idx = pick(rng, products, 0.10 * d)
    products.loc[idx, "category"] = [noisy_case(rng, v) for v in products.loc[idx, "category"]]
    m.add("products", "category_casing_noise", len(idx))
    bad = pick(rng, products, max(0.008 * d, 3 / len(products)))
    products.loc[bad, "list_price"] = rng.choice([0.0, -1.0], len(bad))
    m.add("products", "non_positive_price", len(bad))
    dup = products.loc[pick(rng, products, 0.01 * d, exclude=bad)]
    products = pd.concat([products, dup], ignore_index=True)
    m.add("products", "exact_duplicate_row", len(dup))
    bad_product_ids = set(products.loc[bad, "product_id"])

    # ---- orders (row-level rejects are mutually exclusive so counts are exact)
    orphan = pick(rng, orders, 0.003 * d)
    orders.loc[orphan, "customer_id"] = rng.integers(900000, 999999, len(orphan))
    m.add("orders", "orphan_customer_id", len(orphan))
    future = pick(rng, orders, 0.001 * d, exclude=orphan)
    orders.loc[future, "order_ts"] = [EXTRACTED_AT + timedelta(days=int(rng.integers(30, 400)))
                                      for _ in future]
    m.add("orders", "future_order_ts", len(future))
    status_idx = pick(rng, orders, 0.05 * d)
    orders.loc[status_idx, "status"] = [noisy_case(rng, v) for v in orders.loc[status_idx, "status"]]
    m.add("orders", "status_casing_noise", len(status_idx))
    orders["order_ts"] = mix_ts_formats(rng, orders["order_ts"], 0.25)
    unparse = pick(rng, orders, 0.001 * d, exclude=orphan.union(future))
    orders.loc[unparse, "order_ts"] = rng.choice(["N/A", "", "31/31/2025", "unknown"], len(unparse))
    m.add("orders", "unparseable_order_ts", len(unparse))
    rejected_order_ids = set(orders.loc[orphan.union(future).union(unparse), "order_id"])
    # Re-delivered rows: same order_id arrives again in a later batch (status may be updated).
    redeliver = orders.loc[pick(rng, orders, 0.015 * d, exclude=orphan.union(future).union(unparse))].copy()
    lag = pd.to_timedelta(rng.uniform(1, 72, len(redeliver)), unit="h")
    redeliver["_loaded_at"] = redeliver["_loaded_at"] + lag
    orders = pd.concat([orders, redeliver], ignore_index=True)
    m.add("orders", "redelivered_duplicate", len(redeliver))

    # ---- order items
    clean_mask = ~items["order_id"].isin(rejected_order_ids) & ~items["product_id"].isin(bad_product_ids)
    m.add("order_items", "child_of_rejected_parent", int((~clean_mask).sum()))
    eligible = items.index[clean_mask]
    n_q = int(round(len(items) * 0.004 * d))
    qty_idx = pd.Index(rng.choice(eligible, n_q, replace=False))
    items.loc[qty_idx, "quantity"] = rng.choice([0, -1, -2], len(qty_idx))
    m.add("order_items", "non_positive_quantity", len(qty_idx))
    n_o = int(round(len(items) * 0.003 * d))
    orph_idx = pd.Index(rng.choice(eligible.difference(qty_idx), n_o, replace=False))
    items.loc[orph_idx, "product_id"] = rng.integers(1, 999, len(orph_idx))
    m.add("order_items", "orphan_product_id", len(orph_idx))
    dup = items.loc[pd.Index(rng.choice(eligible.difference(qty_idx).difference(orph_idx),
                                        int(round(len(items) * 0.01 * d)), replace=False))]
    items = pd.concat([items, dup], ignore_index=True)
    m.add("order_items", "exact_duplicate_row", len(dup))

    # ---- payments: occasional double-posted payment event
    dup = payments.loc[pick(rng, payments, 0.005 * d)]
    payments = pd.concat([payments, dup], ignore_index=True)
    m.add("payments", "exact_duplicate_row", len(dup))
    for df, cols in ((payments, ["paid_ts"]), (shipments, ["shipped_ts", "delivered_ts"]),
                     (returns, ["return_ts"])):
        for col in cols:
            df[col] = df[col].map(lambda x: fmt_ts(x) if pd.notna(x) else None)
    orders["_loaded_at"] = orders["_loaded_at"].map(fmt_ts)
    items["_loaded_at"] = items["_loaded_at"].map(fmt_ts)
    return customers, products, orders, items, payments, shipments, returns


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--orders", type=int, default=100_000, help="approximate number of orders")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--dirty-multiplier", type=float, default=1.0,
                    help="scale all defect-injection rates (0 = clean extract)")
    ap.add_argument("--extracted-at", type=datetime.fromisoformat, default=None,
                    help="override extract timestamp (ISO format) for fully reproducible output")
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1] / "data" / "raw")
    args = ap.parse_args()

    global EXTRACTED_AT
    if args.extracted_at:
        EXTRACTED_AT = args.extracted_at
    rng = np.random.default_rng(args.seed)
    manifest = Manifest(seed=args.seed, target_orders=args.orders)
    n_customers = max(int(args.orders / 1.65), 200)  # empirically ~1.65 orders/customer

    products = make_products(rng)
    base_customers = make_customers(rng, n_customers)
    orders, items, payments, shipments, returns = make_orders(rng, base_customers, products)
    customers = add_customer_versions(rng, base_customers)

    tables = inject_defects(rng, manifest, args.dirty_multiplier, customers, products, orders,
                            items, payments, shipments, returns)
    names = ["customers", "products", "orders", "order_items", "payments", "shipments", "returns"]
    args.out.mkdir(parents=True, exist_ok=True)
    for name, df in zip(names, tables, strict=True):
        df = df.copy()
        df["_extracted_at"] = fmt_ts(EXTRACTED_AT)
        df.to_csv(args.out / f"{name}.csv", index=False)
        manifest.row_counts[name] = len(df)
    (args.out / "_manifest.json").write_text(json.dumps(manifest.__dict__, indent=2))
    print(json.dumps(manifest.row_counts, indent=2))


if __name__ == "__main__":
    main()
