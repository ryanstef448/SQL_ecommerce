"""End-to-end pipeline runner for the e-commerce analytics warehouse.

Steps
    1. generate   - synthesize a raw source extract (generator/generate_data.py)
    2. freshness  - dbt source freshness check on the raw extract
    3. build      - dbt build: seeds -> bronze -> silver -> gold -> audit, with all tests
    4. audit      - append a run record (status, test counts, row counts, timings) to
                    audit.pipeline_runs
    5. export     - write gold + audit tables to exports/*.parquet for Power BI
    6. insights   - analysis/insights.py: charts + findings markdown

Usage
    python pipeline.py                         # full run, 100k orders
    python pipeline.py --orders 20000          # smaller extract (CI)
    python pipeline.py --skip-generate         # rebuild from the existing extract
    python pipeline.py --verify-incremental    # prove incremental == full refresh
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import duckdb
from dbt.cli.main import dbtRunner

ROOT = Path(__file__).resolve().parent
DBT_DIR = ROOT / "dbt"
WAREHOUSE = ROOT / "warehouse" / "ecommerce.duckdb"
EXPORT_DIR = ROOT / "exports"
EXPORT_TABLES = [
    "gold.dim_date", "gold.dim_customer", "gold.dim_product", "gold.fct_order_items",
    "gold.fct_orders", "gold.fct_returns", "gold.mart_monthly_kpis", "gold.mart_customer_rfm",
    "gold.mart_cohort_retention", "gold.mart_category_performance",
    "gold.mart_fulfillment_returns", "audit.dq_summary", "audit.dq_reconciliation",
]
ROW_COUNT_TABLES = ["bronze.bronze_orders", "silver.silver_orders", "gold.fct_order_items",
                    "gold.fct_orders", "audit.dq_rejected_rows"]


def log(msg: str) -> None:
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


@contextmanager
def in_dir(path: Path):
    prev = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(prev)


def dbt(*args: str) -> tuple[bool, dict]:
    """Invoke dbt programmatically from the project dir; return (success, run_results)."""
    with in_dir(DBT_DIR):
        res = dbtRunner().invoke([*args, "--profiles-dir", "."])
        results_path = DBT_DIR / "target" / "run_results.json"
        run_results = json.loads(results_path.read_text()) if results_path.exists() else {}
    return res.success, run_results


def summarize(run_results: dict) -> dict:
    counts: dict[str, int] = {}
    for r in run_results.get("results", []):
        rtype = r["unique_id"].split(".")[0]
        counts[f"{rtype}_{r['status']}"] = counts.get(f"{rtype}_{r['status']}", 0) + 1
    return counts


def write_run_log(record: dict) -> None:
    with duckdb.connect(str(WAREHOUSE)) as con:
        con.execute("create schema if not exists audit")
        con.execute("""
            create table if not exists audit.pipeline_runs (
                run_id varchar, started_at timestamp, finished_at timestamp,
                duration_seconds double, status varchar, freshness_status varchar,
                models_ok integer, tests_passed integer, tests_warned integer,
                tests_failed integer, row_counts json, args json
            )""")
        con.execute(
            "insert into audit.pipeline_runs values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [record[k] for k in ("run_id", "started_at", "finished_at", "duration_seconds",
                                 "status", "freshness_status", "models_ok", "tests_passed",
                                 "tests_warned", "tests_failed", "row_counts", "args")],
        )


def row_counts() -> dict:
    with duckdb.connect(str(WAREHOUSE)) as con:
        return {t: con.execute(f"select count(*) from {t}").fetchone()[0] for t in ROW_COUNT_TABLES}


def export_tables() -> None:
    EXPORT_DIR.mkdir(exist_ok=True)
    with duckdb.connect(str(WAREHOUSE)) as con:
        for t in EXPORT_TABLES:
            out = EXPORT_DIR / f"{t.split('.')[1]}.parquet"
            con.execute(f"copy {t} to '{out.as_posix()}' (format parquet)")
    log(f"exported {len(EXPORT_TABLES)} tables to {EXPORT_DIR.relative_to(ROOT)}/")


def fact_fingerprint() -> tuple:
    with duckdb.connect(str(WAREHOUSE)) as con:
        return con.execute("""
            select count(*), sum(net_amount), bit_xor(hash(order_item_sk, net_amount, customer_sk))
            from gold.fct_order_items""").fetchone()


def load_insights_module():
    spec = importlib.util.spec_from_file_location("insights", ROOT / "analysis" / "insights.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_insights(main=None) -> None:
    """Render charts + findings in-process.

    dbt-duckdb holds a read-write connection to the warehouse for the life of this process and
    DuckDB locks the file per process, so a subprocess could not open it. In-process
    connections with the same config share dbt's database instance instead.
    """
    (main or load_insights_module().main)()


def verify_incremental(cutoff: str) -> bool:
    """Load history up to `cutoff`, catch up incrementally, compare with a full rebuild."""
    log(f"incremental check: initial load with load_until={cutoff}")
    ok, _ = dbt("build", "--full-refresh", "--vars", json.dumps({"load_until": cutoff}))
    if not ok:
        return False
    log("incremental check: catch-up run (incremental)")
    ok, _ = dbt("run", "--select", "+fct_order_items")
    incremental = fact_fingerprint()
    log("incremental check: full-refresh rebuild of fct_order_items")
    ok2, _ = dbt("run", "--select", "fct_order_items", "--full-refresh")
    full = fact_fingerprint()
    match = ok and ok2 and incremental == full
    log(f"incremental={incremental} full={full} -> {'MATCH' if match else 'MISMATCH'}")
    return match


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--orders", type=int, default=100_000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--skip-generate", action="store_true")
    ap.add_argument("--skip-insights", action="store_true")
    ap.add_argument("--full-refresh", action="store_true")
    ap.add_argument("--verify-incremental", action="store_true")
    ap.add_argument("--incremental-cutoff", default="2025-09-30")
    args = ap.parse_args()

    started = datetime.now(UTC).replace(tzinfo=None)
    t0 = time.perf_counter()
    WAREHOUSE.parent.mkdir(exist_ok=True)

    if not args.skip_generate:
        log(f"generating raw extract (~{args.orders:,} orders, seed={args.seed})")
        subprocess.run([sys.executable, str(ROOT / "generator" / "generate_data.py"),
                        "--orders", str(args.orders), "--seed", str(args.seed)], check=True)

    dbt("deps")
    if args.verify_incremental and not verify_incremental(args.incremental_cutoff):
        log("FAILED: incremental model diverged from full refresh")
        return 1

    log("checking source freshness")
    fresh_ok, fresh = dbt("source", "freshness")
    freshness_status = ",".join(sorted({r["status"] for r in fresh.get("results", [])})) or "unknown"

    log("running dbt build (models + tests)")
    build_args = ["build"] + (["--full-refresh"] if args.full_refresh else [])
    ok, results = dbt(*build_args)
    counts = summarize(results)

    record = {
        "run_id": str(uuid.uuid4()),
        "started_at": started,
        "finished_at": datetime.now(UTC).replace(tzinfo=None),
        "duration_seconds": round(time.perf_counter() - t0, 1),
        "status": "success" if ok else "failed",
        "freshness_status": freshness_status,
        "models_ok": counts.get("model_success", 0),
        "tests_passed": counts.get("test_pass", 0) + counts.get("unit_test_pass", 0),
        "tests_warned": counts.get("test_warn", 0),
        "tests_failed": counts.get("test_fail", 0) + counts.get("test_error", 0)
        + counts.get("unit_test_fail", 0),
        "row_counts": json.dumps(row_counts() if ok else {}),
        "args": json.dumps(vars(args)),
    }
    write_run_log(record)
    log(f"run {record['status']}: {record['models_ok']} models, {record['tests_passed']} tests passed, "
        f"{record['tests_warned']} warned, {record['tests_failed']} failed "
        f"(freshness: {freshness_status})")
    if not ok:
        return 1

    export_tables()
    if not args.skip_insights:
        run_insights()
    log(f"pipeline complete in {time.perf_counter() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
