# FulfillGuard Public Roadmap

## v0.1 (Current)
- Zero-dependency Python `Decimal` 3PL & parcel audit engine (8 financial discrepancy rules + dispute deadline tracking)
- Native multi-row Shopify Orders CSV support & messy 3PL header inference
- Optional OpenAI-compatible / Ollama LLM schema mapper with strict header validation
- CLI (`audit`, `infer-map`, `demo`, `mcp`), JSON/CSV/Markdown dispute exports, n8n workflow template, and stdio MCP server

## v0.2 — Vendor Presets & Carrier Rate Cards
- Built-in column & fee-code preset library for common 3PLs (ShipBob, ShipHero, Extensiv/3PL Central, Red Stag) and FedEx/UPS CSV billing exports
- Carrier zone/weight rate table CSV loader to quantify exact parcel overcharge recovery on weight/DIM anomalies
- Tiered volume pricing support in `RateCard` (e.g., pick discount brackets above 1,000 / 5,000 orders)

## v0.3 — Multi-Currency & PDF Rate-Card Extraction Helper
- Multi-currency conversion & FX tolerance rules for cross-border EU/UK/CA fulfillment
- Optional `docling` / PDF adapter to draft `RateCard` JSON from signed PDF MSAs with mandatory human verification diff
- GitHub Actions CI matrix & PyPI package publishing

## v0.4 — Web Review UI & Webhook Service
- Lightweight optional FastAPI + local single-file review UI for finance teams to mark disputes `Submitted` / `Credited` and track recovery ROI across billing cycles
