# n8n Integration Guide

Generic n8n AI invoice templates fail in production because they ask an LLM to calculate financial discrepancies directly, causing silent arithmetic hallucinations and broken audit trails.

**FulfillGuard** solves this cleanly:
1. Keep all financial math inside the deterministic `fulfillguard` CLI (`decimal.Decimal` arithmetic, zero LLM math).
2. Let n8n handle triggers, file drops, Slack/email alerts, and human approval routing.

## Setup

1. Install `fulfillguard` on your self-hosted n8n worker or Docker image:
   ```bash
   pip install fulfillguard
   ```
2. Set environment variables in n8n (never hardcode secrets in workflow JSON):
   - `FULFILLGUARD_RATE_CARD`: path to your signed JSON rate card
   - `FULFILLGUARD_INVOICE_CSV`: path to latest 3PL invoice CSV export
   - `FULFILLGUARD_ORDERS_CSV`: path to Shopify / storefront orders CSV
   - `FULFILLGUARD_OUT_DIR`: directory for `audit_report.json`, `dispute_evidence.csv`, and `credit_memo.md`
   - `SLACK_OPS_CHANNEL`: target Slack channel ID/name
3. Import [`fulfillguard_monthly_audit.json`](./fulfillguard_monthly_audit.json) into n8n and attach your Slack credential to the notification node.
