# FulfillGuard

**Open-source 3PL & parcel invoice audit engine for e-commerce operations.**  
*AI handles messy CSV schema mapping. Pure deterministic Python handles every cent of the math.*

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-green.svg)](https://www.python.org/)
[![Zero Core Dependencies](https://img.shields.io/badge/Core%20Dependencies-Zero%20(stdlib)-brightgreen.svg)](#architecture)

---

## Why FulfillGuard?

E-commerce brands routinely lose **2%–8%** of monthly fulfillment spend to silent 3PL and parcel carrier billing leaks—while most 3PL agreements enforce a strict **30-day dispute window** (and FedEx/UPS enforce **180 days**).

Meanwhile, existing generic AI workflow templates fail finance teams because **LLMs hallucinate arithmetic** and spreadsheets break as soon as a 3PL renames CSV columns.

FulfillGuard separates **perception** from **reconciliation**:
1. **Schema Mapping Layer (Offline Heuristics + Optional LLM Adapter)**: Maps arbitrary 3PL CSV headers (`Order #`, `Total ($)`, `Charge Code`) and native multi-row **Shopify Orders CSV** exports into strict typed models—validating any LLM suggestion against real CSV headers before execution.
2. **100% Deterministic Audit Engine (`Decimal` arithmetic)**: Audits every billing line against your signed JSON `RateCard`, storefront orders, SKU weights/dims, and daily storage snapshots.
3. **Dispute-Ready Outputs**: Generates `audit_report.json`, an itemized `dispute_evidence.csv`, and a copy-paste `credit_memo.md` email—plus an **n8n workflow** and a **zero-dependency stdio MCP server** for AI agents.

---

## Built-in 3PL & Carrier Presets (v0.2)

FulfillGuard auto-detects (`--preset auto`, default) or explicitly loads presets for major 3PL and parcel exports:

| Preset | Format Supported | Real-World Quirks Handled |
| :--- | :--- | :--- |
| `shipbob` | ShipBob *Finances → Transactions* CSV | `Charge For Date` ranges (`YYYY-MM-DD - YYYY-MM-DD`), negative `Credit` rows, `Store Order ID` mapping |
| `shiphero` | ShipHero *3PL Billing → Invoices* CSV | `Order Number`, `First Pick` / `Additional Pick` / `Box Fee` / `Label Cost` fee schedules |
| `extensiv` | Extensiv (3PL Central) *Billing Manager* CSV | `Charge Label`, `Confirmed Date`, `Reference Number`, `Total Charge` |
| `fedex` | FedEx Billing Online (FBO) CSV | Quoted fields, `MMM-DD-YYYY` dates (`NOV-30-2026`), spaced negative credits (`" -4.65"`), `Service Type` fallback |
| `ups` | UPS Billing Center (Headered CSV) | Multi-row per tracking number (`Transportation Charge`, `Fuel Surcharge`, `Residential Surcharge`, `Shipping Charge Correction`) without false duplicate flags |

Using another 3PL (e.g., ShipMonk, Red Stag, Deposco) or regional carrier? **[Request a free CSV preset in Discussions →](https://github.com/withinwork/fulfillguard/discussions/1)**

```bash
# List all built-in presets and signature headers
fulfillguard presets

# Audit a ShipBob or FedEx export directly (auto-detected or forced via --preset)
fulfillguard audit \
  --rate-card examples/rate_card_sample.json \
  --invoice examples/presets/shipbob_transactions_sample.csv \
  --orders examples/shopify_orders_sample.csv \
  --storage examples/storage_daily_sample.csv \
  --preset shipbob
```

---

## Audit Rules

| Rule ID | What It Catches |
| :--- | :--- |
| `RATE_CARD_DRIFT` | Pick, extra-unit, pack, receiving, return, or approved accessorial rates exceeding contracted `RateCard` rates (plus line `qty * unit_rate` math errors). |
| `BUNDLE_DOUBLE_BASE_PICK` | Multi-SKU or bundle orders charged multiple `base_pick` fees instead of `1x base_pick + (units - 1) x extra_unit_pick`. |
| `CANCELLED_OR_UNSHIPPED_BILLING` | Fulfillment, pick, pack, or shipping label fees charged on orders marked `cancelled`, `voided`, or `unfulfilled` in Shopify. |
| `DUPLICATE_CHARGE` | Duplicate billing by tracking number, single-unit order pick tuple, or charges carried over from a prior period invoice (`--prior-invoice`). |
| `UNCONTRACTED_FEE_CODE` | Miscellaneous/unapproved surcharges (`ACCT_MGMT_SURCHARGE`, admin fees) absent from your signed rate card schedule. |
| `MIN_FEE_WAIVER_VIOLATION` | Monthly minimum fee charged even when fulfilled order count or qualifying spend cleared the contractual waiver threshold. |
| `STORAGE_PEAK_VS_AVG_MISMATCH` | Monthly pallet/bin storage billed on **peak** inventory count instead of **average daily** inventory across supplied daily snapshots. |
| `DIM_WEIGHT_OR_CARRIER_OVERBILL` | Parcel shipping exceeding quoted cost OR carrier DIM/weight adjustments contradicting SKU catalog weights/box dimensions. |
| `DISPUTE_WINDOW_URGENCY` | Enriches every discrepancy with contractual deadline & urgency (`URGENT <= 7d`, `ACTIONABLE <= 30d`, `EXPIRED`) using 3PL (`30d`) and carrier (`180d`) windows. |

---

## Quickstart (Zero Dependencies)

```bash
git clone https://github.com/withinwork/fulfillguard.git
cd fulfillguard
pip install -e .

# Run the built-in realistic 3PL demo
fulfillguard demo --out-dir ./audit_output
```

Or run directly without installing via `PYTHONPATH=src`:

```bash
PYTHONPATH=src python3 -m fulfillguard.cli demo
```

### Audit Your Own 3PL Invoice

```bash
fulfillguard audit \
  --rate-card examples/rate_card_sample.json \
  --invoice examples/3pl_invoice_messy_sample.csv \
  --orders examples/shopify_orders_sample.csv \
  --sku-catalog examples/sku_catalog_sample.csv \
  --storage examples/storage_daily_sample.csv \
  --audit-date 2026-12-10 \
  --out-dir ./audit_output
```

### Optional AI Column Mapping (OpenAI-Compatible or Local Ollama)

When onboarding a brand-new 3PL export with unfamiliar column names, generate and inspect a deterministic `mapping.json` once—without ever exposing arithmetic to the LLM:

```bash
# Offline heuristic mapping (no API key needed)
fulfillguard infer-map --csv examples/3pl_invoice_messy_sample.csv --out mapping.json

# Optional LLM-assisted header & fee-code mapping (OpenAI / OpenRouter / Ollama)
export FULFILLGUARD_LLM_API_KEY="sk-..."
fulfillguard infer-map --csv unknown_3pl_export.csv --llm --out mapping.json
```

---

## Architecture

```text
  Messy 3PL CSV + Shopify CSV + JSON RateCard + Daily Storage + SKU Catalog
                                     │
                                     ▼
   ┌────────────────────────────────────────────────────────────────────┐
   │  fulfillguard.mapper (Offline Aliases + Optional Validated LLM)    │
   │  Outputs verified MappingSpec (never touches dollar arithmetic)    │
   └─────────────────────────────────┬──────────────────────────────────┘
                                     │
                                     ▼
   ┌────────────────────────────────────────────────────────────────────┐
   │  fulfillguard.audit (100% Deterministic Python Decimal Engine)     │
   │  8 financial rules + dispute window urgency + no double-counting   │
   └─────────────────────────────────┬──────────────────────────────────┘
                                     │
           ┌─────────────────────────┼─────────────────────────┐
           ▼                         ▼                         ▼
   audit_report.json        dispute_evidence.csv       credit_memo.md
                                     │
                        ┌────────────┴────────────┐
                        ▼                         ▼
                  n8n Workflow               MCP Server
         (Schedule -> CLI -> Slack)    (`fulfillguard mcp`)
```

---

## AI Agent (MCP) & n8n Integrations

- **MCP Server (stdio JSON-RPC 2.0)**: Run `fulfillguard mcp` to expose `audit_3pl_invoice`, `infer_csv_mapping`, and `list_vendor_presets` tools to Claude Desktop, Cursor, or custom agent hosts.
- **n8n Workflow**: Import [`integrations/n8n/fulfillguard_monthly_audit.json`](./integrations/n8n/fulfillguard_monthly_audit.json) and follow [`integrations/n8n/README.md`](./integrations/n8n/README.md).

---

## Running Tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](./LICENSE).
