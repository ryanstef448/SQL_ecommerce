# E-Commerce Analytics Warehouse

**dbt · DuckDB · SQL · Python · Medallion architecture · Star schema · Data-quality engineering**

This is an end-to-end analytics engineering project. A messy, multi-table e-commerce source extract
(~590K rows across 7 tables) goes through a tested **bronze → silver → gold** warehouse and comes out
as a star schema, business marts, and a written set of findings and recommendations.

The source data comes from a seeded generator that **injects known data-quality defects at known
rates**. That makes it possible to prove the validation layer works: every injected defect is
caught, with exact counts, on every run.

```bash
pip install -r requirements.txt
python pipeline.py            # generate -> build -> test -> audit -> export -> insights (~1 min)
```

---

## Results at a glance (default run: 100k-order target, seed 42)

| | |
|---|---|
| Raw rows landed (bronze) | **590,533** across 7 source tables |
| Rows quarantined with a reason code | **11,271 (1.9%)**, 11 distinct reject reasons |
| Injected defect classes detected with exact counts | **13 / 13** (`audit.dq_reconciliation`) |
| dbt models / data tests / unit tests | **35 / 80 / 2**, all passing |
| Revenue reconciliation silver → line fact → order fact | exact to the cent |
| Incremental fact vs full refresh | identical (row count, revenue, row-hash fingerprint) |
| Gold layer | 178,704 order lines · 106,870 orders · 60,606 customers (66,770 SCD2 versions) |

Key business findings ([full write-up](docs/findings.md)):
- **Late deliveries more than double return rates** (16.2% vs 7.3% of lines). Two carriers deliver a third of their orders late.
- **Acquisition channel predicts customer value:** email-referral customers repeat at 69% vs 40% for paid social, with 1.8x the spend.
- **Apparel and Footwear are 22% of revenue but 44% of refunds.**
- Quarantined source records leave **$653K** of captured payments unmatched to recognised revenue. That gap goes back to the source-system owners for remediation.

![Late delivery vs returns](docs/img/late_delivery_returns.png)

---

## Architecture

```mermaid
flowchart LR
    G["generator/generate_data.py<br/>seeded synthetic extract<br/>+ injected defects + manifest"] --> R[("data/raw/*.csv")]
    R --> B["BRONZE<br/>raw as-landed, all VARCHAR<br/>+ lineage columns"]
    B --> V["SILVER validation views<br/>type · standardise · dedupe<br/>assign reject_reason"]
    V -->|clean| S["SILVER tables<br/>(restricted: PII)"]
    V -->|rejected| Q[("audit.dq_rejected_rows<br/>quarantine + JSON payload")]
    S --> D["GOLD core<br/>dim_customer (SCD2) · dim_product · dim_date<br/>fct_order_items (incremental, contract)<br/>fct_orders · fct_returns"]
    D --> M["GOLD marts<br/>monthly KPIs · RFM · cohort retention<br/>category P&L · fulfilment vs returns"]
    M --> X["exports/*.parquet → Power BI"]
    M --> I["analysis/insights.py →<br/>docs/findings.md + charts"]
    Q --> A["audit.dq_summary<br/>audit.dq_reconciliation<br/>audit.pipeline_runs"]
```

| Layer | Schema | What happens | Materialisation |
|---|---|---|---|
| Bronze | `bronze` | Land the CSV extract exactly as received (all VARCHAR, so malformed values can't break the load). Stamp `_source_file`, `_ingested_at`. | table |
| Silver | `silver` | `int_*_validated` views type, trim, standardise, parse 3 timestamp formats, deduplicate, check referential integrity, and give every row a `reject_reason`. Clean rows go to `silver_*`. | view → table |
| Gold | `gold` | Kimball star schema: SCD2 customer dimension with point-in-time joins, incremental line-grain fact with an enforced contract, order and returns facts, and five business marts. PII is removed or hashed. | table / incremental |
| Audit | `audit` | Quarantine table, DQ scorecard, reconciliation against the generator's ground truth, and a pipeline run log. | table |

## What's in it

### Data quality engineering
- **Quarantine, don't drop.** Every bronze row ends up in silver or in `audit.dq_rejected_rows`, with a reason code and its full original record as JSON for triage or replay. A row-conservation test enforces `bronze = silver + rejected` for every table.
- **Reject reasons are mutually exclusive and ordered by priority**, e.g. order lines: `duplicate` → `non_positive_quantity` → `orphan_product` → `product_rejected` → `parent_order_rejected`.
- **Ground-truth reconciliation.** The generator writes `_manifest.json` listing exactly how many defects of each class it injected. `audit.dq_reconciliation` unpivots that manifest and compares it with what validation caught; a singular test fails the build on any mismatch.
- **Late-arriving and re-delivered records.** Order headers can arrive again in a later batch; the latest `_loaded_at` wins and older versions are quarantined as `superseded_version`.
- **Governed reference data.** Raw category spellings map to canonical values through a `category_map` seed. A new spelling fails as `unmapped_category` until someone adds it to the seed.

### Testing (82 tests, run on every build)
| Kind | Examples |
|---|---|
| Generic | `unique`, `not_null`, `relationships` (every fact FK → its dimension), `accepted_values` on every code column |
| dbt_utils | `unique_combination_of_columns` on composite grains, `accepted_range` on prices / rates, `expression_is_true` on revenue |
| Singular (business rules) | revenue reconciles across layers · SCD2 windows contiguous with exactly one current row · no future-dated orders · every injected defect caught · row conservation · payments match order totals (finance control, `warn` severity) |
| Unit tests (dbt 1.8+) | order validation rules (mixed date formats, casing, re-delivery, orphan, future, unparseable) · SCD2 window logic |
| Contract | `fct_order_items` has an enforced column-name and type contract, so a schema change fails the build instead of reaching BI |
| Incremental correctness | `pipeline.py --verify-incremental` loads history up to a cutoff, catches up incrementally, and proves the result is identical to a full refresh |
| Claim verification (pytest, `tests/`) | Recomputes every number in this README from the raw CSVs and the core facts (not the marts that produced them): row counts, injected duplicates present in the extract, reconciliation, revenue to the cent, point-in-time SCD2 joins, and the business findings |

I also tested the tests: disabling the orphan-customer rule makes the unit test fail and dbt skips
all 75 downstream nodes. Running the generator at 3x the defect rate still produces a clean build
with 13/13 reconciliation.

### Dimensional modelling
- `dim_customer` is a **Type 2 SCD** built from a CDC-style extract (address and loyalty-tier changes). Facts attach to the customer version that was valid *at order time*.
- `fct_order_items` is **incremental** (`delete+insert` on `order_id, line_number`) with a configurable look-back window for late-arriving data.
- Returns are a **separate fact**: they arrive weeks after the sale, so keeping them out of the sales fact lets that fact stay append-only.

### Governance and security
- Access tiers live in dbt `meta`: `silver` and `audit.dq_rejected_rows` are **restricted** (they contain PII), while `gold` is **analyst-safe**.
- PII columns are tagged (`meta: {pii: true}`). In gold, email appears only as a **SHA-256 hash** (joinable across systems, not readable) plus the domain. Names never leave silver.
- **Lineage and documentation:** every model and key column is described. `dbt docs generate` builds a browsable catalog and DAG, and CI uploads it as a build artifact. The Power BI dashboard is declared as a dbt **exposure**, so its upstream lineage shows in the DAG.

### Operations
- `pipeline.py` runs everything through dbt's Python API. It checks **source freshness**, records each run in `audit.pipeline_runs` (status, test pass/warn/fail counts, row counts per layer, duration) and exports gold to Parquet.
- **CI (GitHub Actions)** runs ruff, then sqlfluff (dbt templater), generates a fresh extract, verifies incremental == full refresh, runs `dbt build`, prints the DQ reconciliation and publishes the docs.

## Business analysis
`analysis/insights.py` queries the marts, renders the charts in `docs/img/`, and writes
[`docs/findings.md`](docs/findings.md). Every number in the findings is computed, not typed, and
each finding ends with a recommendation. Ad-hoc analyses (market-basket lift, promo economics,
12-month LTV by channel) are in `dbt/analyses/`.

| Mart | Question it answers |
|---|---|
| `mart_monthly_kpis` | How are revenue, AOV, margin, refunds, new vs returning customers trending (MoM, YoY, YTD)? |
| `mart_customer_rfm` | Who are our Champions, who is At Risk, and who should a win-back campaign target? |
| `mart_cohort_retention` | How quickly do acquisition cohorts decay, and which channels bring customers who stay? |
| `mart_category_performance` | Which categories earn margin after returns? |
| `mart_fulfillment_returns` | Which carriers deliver late, and what does lateness cost in returns? |

## Power BI dashboard
`exports/` holds the gold star schema as Parquet (`fct_order_items` plus its dimensions, and the
marts). The dashboard is declared as the `executive_sales_dashboard` exposure. Suggested build:

| Page | Visuals | Source |
|---|---|---|
| Executive KPIs | KPI cards (revenue, AOV, GM %, refund rate) with YoY; revenue trend; new vs returning customers | `mart_monthly_kpis` |
| Customers | RFM segment treemap; cohort retention matrix; repeat rate by channel | `mart_customer_rfm`, `mart_cohort_retention` |
| Categories | Revenue vs margin-after-returns by category; return-rate bar | `mart_category_performance` |
| Fulfilment | Late-delivery rate by carrier; return rate on-time vs late | `mart_fulfillment_returns` |
| Data Quality | Quarantined rows by reason; reconciliation status; last pipeline run | `dq_summary`, `dq_reconciliation` |

Model relationships: `fct_order_items[customer_sk] → dim_customer[customer_sk]`,
`[product_id] → dim_product`, `[order_date_key] → dim_date[date_key]` (single direction, many-to-one).

## Repository layout
```
generator/generate_data.py   seeded source-system simulator + defect injection + manifest
dbt/
  models/bronze/             raw ingestion (+ sources with freshness SLAs)
  models/silver/validation/  int_*_validated: typing, standardisation, reject reasons
  models/silver/             clean silver_* tables
  models/gold/core/          dims (SCD2), facts (incremental + contract)
  models/gold/marts/         business marts + Power BI exposure
  models/audit/              quarantine, DQ scorecard, reconciliation
  models/_unit_tests/        dbt unit tests
  tests/                     singular business-rule tests
  macros/                    timestamp parsing, cleaning, PII hashing, bronze ingestion
  seeds/category_map.csv     governed reference data
  analyses/                  ad-hoc analytical SQL
analysis/insights.py         charts + findings generated from gold
pipeline.py                  orchestration, run logging, export, incremental verification
docs/                        findings.md + charts
.github/workflows/ci.yml     lint -> generate -> verify incremental -> build/test -> docs
```

## Running it
```bash
python -m venv .venv && .venv\Scripts\activate          # Windows (source .venv/bin/activate on macOS/Linux)
pip install -r requirements-dev.txt

python pipeline.py                        # full run (~100k orders)
python pipeline.py --orders 20000         # smaller / faster
python pipeline.py --verify-incremental   # also prove incremental == full refresh
python -m pytest tests -q                 # verify README claims against the built warehouse
python generator/generate_data.py --dirty-multiplier 3   # stress-test DQ with 3x defects

cd dbt
dbt build --profiles-dir .                # models + tests
dbt docs generate --profiles-dir . && dbt docs serve --profiles-dir .   # lineage & catalog
sqlfluff lint models tests
```

## Design notes and limitations
- **The data is synthetic.** Behaviours such as carrier lateness → returns and channel → retention were designed into the generator, so the findings show the analytical method; they are not discoveries about a real business. The value of the synthetic source is that data-quality coverage can be *proven* against ground truth.
- **DuckDB stands in for a cloud warehouse.** The models are standard dbt SQL and would port to Snowflake or BigQuery with an adapter change and small dialect edits (e.g. `try_strptime`).
- Refunds are attributed to the month the order was placed, so the latest months under-report refunds until their return window closes.
