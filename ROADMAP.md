# FulfillGuard Public Roadmap

## v0.1 (Shipped)
- Zero-dependency Python `Decimal` 3PL & parcel audit engine (8 financial discrepancy rules + dispute deadline tracking)
- Native multi-row Shopify Orders CSV support & messy 3PL header inference
- Optional OpenAI-compatible / Ollama LLM schema mapper with strict header validation
- CLI (`audit`, `infer-map`, `demo`, `mcp`), JSON/CSV/Markdown dispute exports, n8n workflow template, and stdio MCP server

## v0.2 (Current) — Built-in 3PL & Carrier Presets
- Built-in column & fee-code preset library with auto-detection (`--preset auto|shipbob|shiphero|extensiv|fedex|ups`)
- Real-world carrier/3PL parsing hardening: FedEx `MMM-DD-YYYY` dates & spaced negative credits, ShipBob date ranges & credits, UPS multi-row surcharges
- `fulfillguard presets` CLI subcommand and `list_vendor_presets` MCP tool

## v0.3 — Carrier Zone Rate Tables & Tiered Volume Pricing
- Carrier zone/weight rate table CSV loader to quantify exact parcel overcharge recovery on weight/DIM anomalies
- Tiered volume pricing support in `RateCard` (e.g., pick discount brackets above 1,000 / 5,000 orders)
- Multi-currency conversion & FX tolerance rules for cross-border EU/UK/CA fulfillment

## v0.4 — PDF Rate-Card Helper & Local Review UI
- Optional `docling` / PDF adapter to draft `RateCard` JSON from signed PDF MSAs with mandatory human verification diff
- Lightweight optional local review UI for finance teams to mark disputes `Submitted` / `Credited` and track recovery ROI across billing cycles
