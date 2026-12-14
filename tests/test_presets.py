"""Unit and end-to-end tests for built-in 3PL and parcel carrier CSV presets."""

from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import date
from decimal import Decimal
from pathlib import Path

from fulfillguard.audit import audit_invoice
from fulfillguard.cli import main
from fulfillguard.loaders import (
    load_invoice_csv,
    load_orders_csv,
    load_rate_card,
    load_sku_catalog_csv,
    load_storage_snapshots_csv,
    parse_date,
    parse_decimal,
)
from fulfillguard.mcp_server import handle_jsonrpc_request
from fulfillguard.models import RateCard
from fulfillguard.presets import detect_preset, get_preset, list_presets

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES_DIR = REPO_ROOT / "examples"
PRESETS_DIR = EXAMPLES_DIR / "presets"


class VendorPresetsTests(unittest.TestCase):
    def test_list_and_get_presets(self) -> None:
        names = [p.name for p in list_presets()]
        self.assertEqual(names, ["extensiv", "fedex", "shipbob", "shiphero", "ups"])
        self.assertEqual(get_preset("ShipBob").name, "shipbob")
        with self.assertRaises(ValueError):
            get_preset("nonexistent_vendor")

    def test_fedex_and_shipbob_date_and_credit_parsing(self) -> None:
        self.assertEqual(parse_date("NOV-30-2026"), date(2026, 11, 30))
        self.assertEqual(parse_date("JAN-15-2027"), date(2027, 1, 15))
        self.assertEqual(parse_date("2026-11-01 - 2026-11-30"), date(2026, 11, 30))
        self.assertEqual(parse_decimal(" -4.65"), Decimal("-4.65"))
        self.assertEqual(parse_decimal("-$4.50"), Decimal("-4.50"))

    def test_generic_csv_does_not_false_detect_vendor_preset(self) -> None:
        headers = ["Row ID", "Bill Date", "Order #", "Tracking No", "Charge Code", "Notes", "Qty", "Unit Cost", "Total ($)"]
        self.assertIsNone(detect_preset(headers))

    def test_shipbob_preset_auto_detect_and_audit(self) -> None:
        rc = load_rate_card(EXAMPLES_DIR / "rate_card_sample.json")
        orders = load_orders_csv(EXAMPLES_DIR / "shopify_orders_sample.csv")
        storage = load_storage_snapshots_csv(EXAMPLES_DIR / "storage_daily_sample.csv")

        lines, spec = load_invoice_csv(PRESETS_DIR / "shipbob_transactions_sample.csv", rate_card=rc)
        self.assertEqual(spec.source, "preset:shipbob")
        report = audit_invoice(lines, rc, orders=orders, storage_snapshots=storage, audit_date=date(2026, 12, 10))
        # Bundle $4.10 + Cancelled $2.50 + Storage peak $162.00 = $168.60; clean pick & negative credit untouched.
        self.assertEqual(len(report.discrepancies), 3)
        self.assertEqual(report.total_recoverable, Decimal("168.60"))

    def test_shiphero_preset_auto_detect_and_audit(self) -> None:
        rc = load_rate_card(EXAMPLES_DIR / "rate_card_sample.json")
        orders = load_orders_csv(EXAMPLES_DIR / "shopify_orders_sample.csv")

        lines, spec = load_invoice_csv(PRESETS_DIR / "shiphero_billing_sample.csv", rate_card=rc)
        self.assertEqual(spec.source, "preset:shiphero")
        report = audit_invoice(lines, rc, orders=orders, audit_date=date(2026, 12, 10))
        # Rate drift $0.35 + Cancelled $2.50 + Monthly minimum waiver $500.00 = $502.85; clean pick & box fee untouched.
        self.assertEqual(len(report.discrepancies), 3)
        self.assertEqual(report.total_recoverable, Decimal("502.85"))

    def test_extensiv_preset_auto_detect_and_audit(self) -> None:
        rc = load_rate_card(EXAMPLES_DIR / "rate_card_sample.json")
        orders = load_orders_csv(EXAMPLES_DIR / "shopify_orders_sample.csv")

        lines, spec = load_invoice_csv(PRESETS_DIR / "extensiv_charges_sample.csv", rate_card=rc)
        self.assertEqual(spec.source, "preset:extensiv")
        report = audit_invoice(lines, rc, orders=orders, audit_date=date(2026, 12, 10))
        # Duplicate $6.20 + Rate drift $0.40 + Uncontracted admin fee $45.00 = $51.60.
        self.assertEqual(len(report.discrepancies), 3)
        self.assertEqual(report.total_recoverable, Decimal("51.60"))

    def test_fedex_preset_auto_detect_and_audit(self) -> None:
        rc = load_rate_card(EXAMPLES_DIR / "rate_card_sample.json")
        orders = load_orders_csv(EXAMPLES_DIR / "shopify_orders_sample.csv")
        skus = load_sku_catalog_csv(EXAMPLES_DIR / "sku_catalog_sample.csv")

        lines, spec = load_invoice_csv(PRESETS_DIR / "fedex_fbo_sample.csv", rate_card=rc)
        self.assertEqual(spec.source, "preset:fedex")
        report = audit_invoice(lines, rc, orders=orders, sku_catalog=skus, audit_date=date(2026, 12, 10))
        # Order #1004 overquoted ($9.20 vs $6.20 = $3.00) + Order #1005 DIM weight adjustment ($11.75) = $14.75.
        # Clean #1003 and negative credit " -4.65" on #1006 are not flagged.
        self.assertEqual(len(report.discrepancies), 2)
        self.assertEqual(report.total_recoverable, Decimal("14.75"))
        self.assertTrue(all(d.urgency == "OPEN" for d in report.discrepancies))  # 180-day carrier window

    def test_ups_preset_multi_row_surcharges_and_duplicates(self) -> None:
        rc = RateCard(
            vendor_name="UPS",
            base_pick_fee=Decimal("2.50"),
            extra_unit_pick_fee=Decimal("0.45"),
            approved_accessorials={
                "fuel_surcharge": Decimal("1.50"),
                "residential_surcharge": Decimal("5.00"),
            },
        )
        orders = load_orders_csv(EXAMPLES_DIR / "shopify_orders_sample.csv")
        lines, spec = load_invoice_csv(PRESETS_DIR / "ups_billing_sample.csv", rate_card=rc)
        self.assertEqual(spec.source, "preset:ups")
        report = audit_invoice(lines, rc, orders=orders, audit_date=date(2026, 12, 10))
        # #1003 UPS Ground ($6.20) & Fuel ($1.25 <= $1.50) are clean (no false duplicate across rows!);
        # #1003 Residential Surcharge ($5.75 vs $5.00 cap -> $0.75 drift)
        # #1005 Shipping Charge Correction ($13.50, 6.0 lb vs 0.65 lb expected)
        # #1006 Duplicate UPS Ground ($6.20)
        # Total = 0.75 + 13.50 + 6.20 = $20.45
        self.assertEqual(len(report.discrepancies), 3)
        self.assertEqual(report.total_recoverable, Decimal("20.45"))

    def test_cli_presets_and_mcp_list_presets(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["presets", "--json"])
        self.assertEqual(code, 0)
        listed = json.loads(buf.getvalue())
        self.assertEqual(len(listed), 5)

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            code2 = main(
                [
                    "audit",
                    "--rate-card",
                    str(EXAMPLES_DIR / "rate_card_sample.json"),
                    "--invoice",
                    str(PRESETS_DIR / "fedex_fbo_sample.csv"),
                    "--orders",
                    str(EXAMPLES_DIR / "shopify_orders_sample.csv"),
                    "--preset",
                    "fedex",
                    "--audit-date",
                    "2026-12-10",
                    "--json",
                ]
            )
        self.assertEqual(code2, 0)
        self.assertEqual(json.loads(buf2.getvalue())["summary"]["total_recoverable"], "14.75")

        mcp_resp = handle_jsonrpc_request(
            {
                "jsonrpc": "2.0",
                "id": 99,
                "method": "tools/call",
                "params": {"name": "list_vendor_presets", "arguments": {}},
            }
        )
        assert mcp_resp is not None
        self.assertFalse(mcp_resp["result"]["isError"])
        mcp_payload = json.loads(mcp_resp["result"]["content"][0]["text"])
        self.assertEqual(len(mcp_payload["presets"]), 5)


if __name__ == "__main__":
    unittest.main()
